# -*- coding: utf-8 -*-
"""Test Grid G0 Fast L1 (C-001..C-010, C-078, C-079) senza sottoprocessi reali."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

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
    bad_py = tmp_path / "bad_syn.py"
    bad_py.write_text("def (\n", encoding="utf-8")
    good_py = tmp_path / "good_imp.py"
    good_py.write_text("import os\nfrom sys import path\nload_nk_script_module('platform_runner')\n_LAZY_EXPORT_MAP = {'X': ('mod_x', 'X')}\n", encoding="utf-8")
    (mini_ws / "scripts/dep_x.py").write_text("import platform_runner\n", encoding="utf-8")
    gt._REV_GRAPH_CACHE.clear()
    for i in range(18):
        gt._REV_GRAPH_CACHE[(f"k{i}", None, ())] = ({}, [])
    g1, e1 = gt._build_reverse_import_graph(mini_ws)
    g2, e2 = gt._build_reverse_import_graph(mini_ws)
    (mini_ws / "scripts/bad_ws.py").write_text("def (\n", encoding="utf-8")
    _, e_bad = gt._build_reverse_import_graph(mini_ws)
    (mini_ws / "scripts/bad_ws.py").unlink(missing_ok=True)
    gt._REV_GRAPH_CACHE.clear()
    tia_chk = (
        len(fp_sig), fp_sig[0], fp_sig[1][2] > 0,
        gt._extract_single_file_tokens(tmp_path / "no_such.py", "no_such.py"),
        (gt._extract_single_file_tokens(bad_py, "bad_syn.py")[1] or "").startswith("bad_syn.py:"),
        {"os", "sys", "platform_runner", "mod_x"}.issubset(gt._extract_single_file_tokens(good_py, "good_imp.py")[0]),
        len(gt._REV_GRAPH_CACHE) <= 16, e1, "scripts/dep_x.py" in g1.get("scripts/platform_runner.py", set()),
        (g2, e2) == (g1, e1), any("bad_ws.py" in msg for msg in e_bad),
    )
    assert tia_chk == (2, ("miss.py", 0, 0), True, (set(), None), True, True, True, [], True, True, True)
    exp_def = min(10, max(2, os.cpu_count() or 4))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "cpu_count", lambda: None)
        no_cpu = pp.resolve_worker_count(20, {})
    w_chk = (
        pp.resolve_worker_count(0, {}), pp.resolve_worker_count(1, {}), pp.resolve_worker_count(2, {}),
        pp.resolve_worker_count(20, {}), pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "6"}),
        pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "99"}), pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "bad"}),
        no_cpu,
    )
    assert w_chk == (1, 1, 2, exp_def, 6, 12, exp_def, 4)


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


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


def _w2_task_ids(wave: Any) -> List[str]:
    return [t.task_id for t in wave.tasks]


def _w2_task_lanes(wave: Any) -> List[Tuple[str, Optional[str]]]:
    return [(t.task_id, t.lane_id) for t in wave.tasks]


def _assert_grid_manifest_paths_valid(gm: Any, ws_root: Path) -> None:
    missing = gm.validate_paths_exist(ws_root)
    if ws_root.name.startswith("nk_sandbox_"):
        assert set(missing).issubset(_BUILDER_STRIPPED_MANIFEST_PATHS)
    else:
        assert missing == []


_BUILDER_STRIPPED_MANIFEST_PATHS = frozenset({
    "tests/evals/skill_golden_eval_set.json",
    "nk_tracking/oracle_lock.json",
    "nk_tracking/oracle_lock_holdout.json",
    "nk_tracking/governance_lock.json",
})


def test_c007_test_grid_and_catalog_strict_contracts(tmp_path: Path) -> None:
    """[C-007] Validazione Pydantic v2 strict EX-19, manifest, shards, dashboard_node e frozen."""
    import schemas

    tgc = load_script_by_relpath("test_grid_contracts", "scripts/schemas/test_grid_contracts.py")
    cat = load_script_by_relpath("test_grid_contracts", "scripts/schemas/test_grid_contracts.py")
    caps = tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=30)
    gm = schemas.TestGridManifestV1.model_validate_json((WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json").read_text(encoding="utf-8-sig"))
    _assert_grid_manifest_paths_valid(gm, WORKSPACE_ROOT)
    reg_man = json.loads((WORKSPACE_ROOT / "nk_genome/nk_registry_manifest.json").read_text(encoding="utf-8"))
    assert (
        caps.l1_max + caps.l2_max + caps.l3_max, len(gm.grids), len(gm.contracts) >= 35,
        "TestGridManifestV1" in schemas.__all__, "from _internal" not in Path(cat.__file__).read_text(encoding="utf-8"),
        cat.SkillFrontmatterContract(name="NK-Test-Skill", description="Valid", domain_id="DOM-01", dashboard_node="Hub").dashboard_node,
        schemas.SkillFrontmatterContract(name="NK-Id", description="Ok", domain_id="DOM-02", dashboard_node=0).dashboard_node,
        schemas.RegistryManifestContract.model_validate(reg_man).version, "pytest.ini" in gm.validate_paths_exist(tmp_path),
    ) == (150, 7, True, True, True, "Hub", 0, "1.0.0-Generation", True)
    for sh_name in ("DOM-00.json", "DOM-01.json", "DOM-06.json"):
        assert schemas.DomainShardContract.model_validate(json.loads((WORKSPACE_ROOT / "nk_genome/shards" / sh_name).read_text(encoding="utf-8"))).domain_id == sh_name[:-5]
    for bad_fn in (
        lambda: tgc.GridTierCaps(l1_max=100, l2_max=30, l3_max=5),
        lambda: tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=31),
        lambda: tgc.ContractSpec(contract_id="C-001", grid_id="G0", title="Valid title", target_scripts=("a.py",), extra_k=1),
        lambda: cat.SkillFrontmatterContract(name="NK-Test", description="Bad", domain_id="DOM-99"),
        lambda: cat.AgentFrontmatterContract(name="NK-Agent", description="Bad", domain_id="DOM-01", rogue=True),
        lambda: schemas.SkillFrontmatterContract(name="NK-Bad", description="No", domain_id="DOM-01", dashboard_node=True),
        lambda: schemas.DomainShardContract.model_validate({"domain_id": "DOM-00"}),
        lambda: schemas.ContractSpec(contract_id="C-099", grid_id="G0", title="Traversal test", target_scripts=("../evil.py",)),
        lambda: schemas.NKHandoffEnvelopeV2.model_validate({"steps": -1}),
        lambda: schemas.ProgressEvent(event_id="e1", task_id="t1", step_index=0, event_type="STARTED", details={"x": float("nan")}),
    ):
        with pytest.raises(ValidationError):
            bad_fn()
    node_ro = schemas.TaskDAGNode.create("n_ro", "op", "ag")
    with pytest.raises(ValidationError):
        node_ro.status = "COMPLETED"


def test_c009_cleanup_lease_ops_and_heartbeat_signaler(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-009: --lease-op register/list/release in-process."""
    scds = load_nk_script_module("platform_runner")
    rc1, out1, _ = call_script_main_captured(
        scds, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "register", "--ports", "8123", "--json"]
    )
    rc2, out2, _ = call_script_main_captured(
        scds, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "list", "--json"]
    )
    rc3, out3, _ = call_script_main_captured(
        scds, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "release", "--json"]
    )
    assert rc1 == 0
    assert json.loads(out1)["lease_op"] == "register"
    assert rc2 == 0
    assert json.loads(out2)["count"] >= 1
    assert rc3 == 0
    assert json.loads(out3)["released_count"] >= 1


def test_c010_grid_tia_fail_closed_and_tas_ssot_reconciliation(tmp_path: Path) -> None:
    """Verifica C-010: trigger fail-closed Grid TIA su mini-ws rapido, depth-2 e JUnit sync."""
    gt = load_script_by_relpath("grid_tia", "scripts/_internal/nk_common/grid_tia.py")
    tas = load_script_by_relpath("tas_ssot_io", "scripts/_internal/nk_common/tas_ssot_io.py")
    mini_ws = _build_mini_tia_ws(tmp_path)
    plan_trig = gt.select_grid_targets(mini_ws, ["pytest.ini"], tier="T1")
    plan_g0 = gt.select_grid_targets(mini_ws, ["scripts/platform_runner.py"], tier="T1")
    plan_g3 = gt.select_grid_targets(mini_ws, ["scripts/nk_session_bootstrap.py"], tier="T1")
    assert (plan_trig.mode, "FAIL_CLOSED_TRIGGER:pytest.ini" in plan_trig.fail_closed_reasons, plan_g0.mode, "KERNEL_GRID_G0_CHANGED" in plan_g0.fail_closed_reasons) == ("FULL_GRID", True, "FULL_GRID", True)
    assert (plan_g3.mode, "G3" in plan_g3.impacted_grids, "tests/test_g0_p0_fast.py" in plan_g3.target_test_files, gt._expand_depth2(["a.py"], {"a.py": {"b.py"}, "b.py": {"c.py"}, "c.py": {"d.py"}})) == ("GRID_SELECTIVE", True, True, {"a.py", "b.py", "c.py"})

    junit_p = tmp_path / "junit.xml"
    junit_p.write_text('<testsuite tests="5" failures="0" errors="0" skipped="1" time="0.42"/>', encoding="utf-8")
    parsed = tas.parse_pytest_summary("4 passed, 1 skipped, 2 xfailed, 3 deselected in 0.42s", "", junit_xml_path=junit_p)
    assert (parsed["passed"], parsed["xfailed"], parsed["deselected"], parsed["tests_skipped"]) == (4, 2, 3, 3)
    _verify_grid_tia_and_worker_helpers(gt, mini_ws, tmp_path)
    (mini_ws / "scripts" / "dead_retired.py").write_text("x = 1\n", encoding="utf-8")
    (mini_ws / ".staging").mkdir(parents=True, exist_ok=True)
    (mini_ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/dead_retired.py", "scripts/readded.py"]), encoding="utf-8")
    (mini_ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (mini_ws / ".staging" / "scripts" / "readded.py").write_text("y = 2\n", encoding="utf-8")
    ov_scripts = gt._collect_overlay_scripts(mini_ws)
    assert ("scripts/dead_retired.py" in ov_scripts, "scripts/readded.py" in ov_scripts, "scripts/platform_runner.py" in ov_scripts) == (False, True, True)


def test_c007_ledger_lock_io_branches_and_stale_recovery(tmp_path: Path) -> None:
    """Verifica C-007/C-009: PIDFileLock (reap/stale), LedgerMutexLock, worker_budget cap12 e lane_leases."""
    from _internal.nk_common import command_ledger as wb, lane_leases as ll, ledger_runtime as lli

    stale_p, busy_p, corrupt_p = _prepare_lock_fixtures(tmp_path)
    with lli.LedgerMutexLock(tmp_path / "ledger.jsonl"):
        ok_lock = lli.PIDFileLock(tmp_path / "ok.lock")
        assert (ok_lock.acquire(timeout_sec=0.0), ok_lock.acquired) == (True, True)
        ok_lock.release()
    with pytest.raises(TimeoutError):
        with lli.PIDFileLock(busy_p, acquire_timeout_sec=0.0):
            assert busy_p.exists()
    stale_lock, corrupt_lock = lli.PIDFileLock(stale_p, stale_timeout_sec=1.0), lli.PIDFileLock(corrupt_p, stale_timeout_sec=1.0)
    reap_lk = lli.PIDFileLock(tmp_path / "reap_test.lock", stale_timeout_sec=2.0)
    reap_p = reap_lk.lock_file.with_name(f".{reap_lk.lock_file.name}.reap")
    reap_p.write_text("", encoding="utf-8")
    old_t = time.time() - 10.0
    os.utime(reap_p, (old_t, old_t))
    reap_lk._claim_stale_lock(os.getpid(), ("__corrupt__",))
    got_lock = [
        lli._active_kernel32() is not None,
        lli._resolve_physical_lock_path(tmp_path / "a.lock") == tmp_path / "a.lock",
        lli._resolve_physical_lock_path(Path("G:/Il mio Drive/Antigravity/a.lock")) != Path("G:/Il mio Drive/Antigravity/a.lock"),
        lli.PIDFileLock._is_pid_alive(0), lli.PIDFileLock._is_pid_alive(os.getpid()), lli.PIDFileLock._is_pid_alive(99999999),
        lli.PIDFileLock(busy_p, stale_timeout_sec=30.0).acquire(timeout_sec=0.0),
        stale_lock.acquire(timeout_sec=0.2), corrupt_lock.acquire(timeout_sec=0.2), not reap_p.exists(),
    ]
    assert got_lock == [True, True, True, False, True, False, False, True, True, True]
    stale_lock.release()
    corrupt_lock.release()

    wb_path, reg_a = tmp_path / "wb_custom.json", tmp_path / "leases_a.json"
    with wb.WorkerBudgetSlot(4, budget_path=wb_path) as slot:
        slot_chk = (slot.workers, slot._mutex_name.startswith("Local\\NK_WorkerBudget_"), wb_path.is_file())
    ll.register_runtime_lease(tmp_path, lane_id="la", registry_path=reg_a)
    got_wb = [
        wb.compute_fair_worker_budget(4, 1, cap=12), wb.compute_fair_worker_budget(20, 1, cap=12), wb.compute_fair_worker_budget(4, 12, cap=12),
        slot_chk, ll._leases_mutex_name(reg_a, reg_a).startswith("Local\\NK_RuntimeLeases_"),
        ll._leases_mutex_name(reg_a, None) == ll._LEASES_MUTEX_NAME, len(ll.list_active_leases(tmp_path, registry_path=reg_a)),
    ]
    assert got_wb == [4, 12, 1, (4, True, True), True, True, 1]
    outside, junc = tmp_path / "out_lease", tmp_path / "junc_lease"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            ll.list_active_leases(registry_path=junc / "leases.json")
    finally:
        _rm_reparse_dir(junc)


def test_c007_dag_wave_scheduler_kahn_coloring_and_errors() -> None:
    """Verifica C-007: Kahn wave scheduling, conflict graph coloring, get_ready_wave, F-08/F-09/F-10 ed errori DAG."""
    from _internal.nk_common import dag_wave_scheduler as dws
    from schemas import TaskDAGNode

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

    p_dir = TaskDAGNode.create("p_dir", "edit", "NK-Builder-Agent", declared_write_set=["scripts/foo/"])
    p_sub = TaskDAGNode.create("p_sub", "edit", "NK-Builder-Agent", declared_write_set=["scripts/foo/bar.py"])
    p_sib = TaskDAGNode.create("p_sib", "edit", "NK-Builder-Agent", declared_write_set=["scripts/foobar.py"])
    p_other = TaskDAGNode.create("p_other", "edit", "NK-Builder-Agent", target_repo_root="repo2", declared_write_set=["scripts/foo/bar.py"])
    plan_f10 = dws.compute_parallel_waves([p_dir, p_sub, p_sib, p_other], max_lanes=4)
    l_a = TaskDAGNode.create("la", "edit", "NK-Builder-Agent", lane_id="w_0_0", declared_write_set=["a.py"])
    l_b = TaskDAGNode.create("lb", "edit", "NK-Builder-Agent", lane_id="w_0_0", declared_write_set=["b.py"])
    l_auto = TaskDAGNode.create("lc", "edit", "NK-Builder-Agent", declared_write_set=["c.py"])
    plan_f09 = dws.compute_parallel_waves([l_a, l_b, l_auto], parent_lane_prefix="w", max_lanes=4)
    r_w = TaskDAGNode.create("rw", "edit", "NK-Builder-Agent", lane_id="w_0_0", declared_write_set=["r.py"])
    r_ro = TaskDAGNode.create("rro", "audit", "NK-Security-Auditor")
    c_w1 = TaskDAGNode.create("cw1", "edit", "NK-Builder-Agent", declared_write_set=["c1.py"])
    c_w2 = TaskDAGNode.create("cw2", "edit", "NK-Builder-Agent", declared_write_set=["c2.py"])
    c_ro = TaskDAGNode.create("cro", "audit", "NK-Security-Auditor")
    rw1 = dws.get_ready_wave([r_w, c_w1, c_w2, c_ro], (), ("rw",), max_lanes=2, parent_lane_prefix="w")
    rw2 = dws.get_ready_wave([r_ro, c_w1, c_ro], (), ("rro",), max_lanes=2, max_ro_per_wave=1)
    f08_f09_f10 = (
        list(map(_w2_task_ids, plan_f10.waves)),
        (_w2_task_lanes(plan_f09.waves[0]), _w2_task_lanes(plan_f09.waves[1])),
        (_w2_task_lanes(rw1), _w2_task_ids(rw2)),
    )
    assert f08_f09_f10 == (
        [["p_dir", "p_other", "p_sib"], ["p_sub"]],
        ([("la", "w_0_0"), ("lc", "w_0_1")], [("lb", "w_0_0")]),
        ([("cro", None), ("cw1", "w_0_1")], ["cw1"]),
    )


def test_c009_parallel_cli_ops_gc_and_discover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Protegge lane attive live/lease/PID corrotti in GC e discovery write-set."""
    from _internal.nk_common import dag_wave_scheduler as pco_w, lane_leases as pco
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
    assert pco_w._discover_staged_lanes_write_sets(repo).get("lane_disc") == ["scripts/ok.py"]
    (repo2 / ".staging").mkdir(parents=True)
    register_lane(repo2, "lane_reg", "cid_reg_1234", declared_write_set=["scripts/reg.py"])
    assert pco_w._discover_staged_lanes_write_sets(repo2) == {"lane_reg": ["scripts/reg.py"]}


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
    reg_90 = lr.register_lane(repo, "g0_lane_ttl90", "cid_owner", claim_ttl_sec=90.0, base_repo_seq=1)
    lc_chk = (
        claimed["claimed_by"],
        lr.verify_lane_access(repo, "g0_lane", "cid_child"),
        lr.verify_lane_access(repo, "g0_lane", "cid_stranger"),
        lr.verify_lane_access(repo, "bad lane!", "cid_owner"),
        lr.refresh_lane_claim(repo, "g0_lane", "cid_owner")["last_heartbeat_by"],
        lr.list_active_lanes(repo, redact_owner=True)["g0_lane"]["owner_cid"],
        reg_90["lane_id"],
        lr.release_lane(repo, "g0_lane_ttl90", "cid_owner"),
    )
    assert lc_chk == ("cid_child", (True, "authorized_child"), (False, "foreign_cid_denied"), (False, "invalid_lane_id"), "cid_owner", "<redacted>", "g0_lane_ttl90", True)
    with pytest.raises(ValueError):
        lr.register_lane(repo, "g0_lane2", "cid_owner", claim_ttl_sec=180.0, base_repo_seq=1)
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
    """[C-001][C-002] Copre win32_proc scan/target branches e cleanup_cli filters, collect e lease plan."""
    import _internal.safe_cleanup_dev_servers as cc
    wp = cc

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

    c_ok = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=777)
    c_skip = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=888)
    ps_stub = SimpleNamespace(CONN_LISTEN="LISTEN", net_connections=lambda kind="inet": [c_ok, c_skip])
    monkeypatch.setattr(cc, "get_active_leased_pids_and_ports", lambda *_a, **_k: ({111}, {8080}))
    monkeypatch.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {111, 222})
    monkeypatch.setattr(cc, "kill_pid_tree", lambda _p: True)
    monkeypatch.setattr(cc.time, "sleep", lambda _s: None)
    ports, to_kill, sk_pids, sk_ports, term = cc._execute_cleanup_plan(tmp_path, "8000,8080", "la", True, False)
    monkeypatch.setattr(cc, "list_active_leases", lambda *_a, **_k: [{"lane_id": "LA"}, {"lane_id": "LB"}])
    cc_chk = (
        cc._port_in_filter(8000, None, {8000}), cc._port_in_filter(8000, (3000, 9000), None), cc._port_in_filter(8000, None, None),
        cc._resolve_effective_strict(None, None, True), cc._resolve_effective_strict(tmp_path, None, None), cc._resolve_effective_strict(None, None, None),
        cc._collect_psutil_pids(ps_stub, lambda pid, _w, strict_scope=False: pid == 777, tmp_path, True, None, {8000}, leased_pids={888}),
        (ports, to_kill, sk_pids, sk_ports, term),
        cc._lease_op_list(SimpleNamespace(workspace_root=str(tmp_path), lane_id="la"), tmp_path)["count"],
    )
    assert cc_chk == (True, True, False, True, True, False, {777}, ([8000, 8080], {222}, [111], [8080], [222]), 1)


def _assert_g0_node_sharding_and_timeout(pp: Any, tmp_path: Path) -> None:
    import subprocess, types
    from _internal.nk_common import pytest_parallel as pst

    sh_dir = tmp_path / "sh_node"
    (sh_dir / "tests").mkdir(parents=True)
    waits: list[float] = []
    seen_cov: list[bool] = []
    with pytest.MonkeyPatch.context() as mp_to:
        mp_to.setenv("TEMP", str(tmp_path))
        cache_p = pp._timings_cache_path()
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps({"rk_h:full": {"tests/test_heavy.py": 8000, "tests/test_2499.py": 2499, "tests/test_bad.py": 8100, "tests/test_few.py": 8100, "tests/test_light.py": 500}}), encoding="utf-8")
        nodes_src = "".join(f"def test_n{i}():\n    assert True\n" for i in range(4)) + "async def test_a():\n    pass\nclass TestB:\n    pass\n"
        for nm, txt in (("test_heavy.py", nodes_src), ("test_2499.py", nodes_src), ("test_bad.py", "def x(:\n"), ("test_few.py", "def test_f0():\n    pass\n"), ("test_light.py", "def test_l0():\n    pass\n")):
            (sh_dir / "tests" / nm).write_text(txt, encoding="utf-8")
        t_shards = pst.partition_targets_lpt(["tests/test_heavy.py", "tests/test_2499.py", "tests/test_bad.py", "tests/test_few.py", "tests/test_light.py"], sh_dir, 5, profile="full", repo_key="rk_h")
        flat_t = [t for sh in t_shards for t in sh]
        s_one = pst.partition_targets_lpt(["tests/test_heavy.py"], sh_dir, 1, profile="full", repo_key="rk_h")
        def _raise_to(**_k: Any) -> Any:
            raise subprocess.TimeoutExpired("p", 0.1)
        def _fake_popen(_cmd: Any, **kw: Any) -> Any:
            seen_cov.append("COVERAGE_FILE" in kw.get("env", {}))
            if len(seen_cov) == 1:
                return types.SimpleNamespace(pid=0, wait=_raise_to, kill=lambda: None)
            return types.SimpleNamespace(pid=0, wait=lambda **wk: (waits.append(wk["timeout"]), 0)[1], kill=lambda: None)
        mp_to.setattr(pp.subprocess, "Popen", _fake_popen)
        to_res = pp._run_single_worker(0, ["tests/test_light.py"], sh_dir, sh_dir / "mr_to", {}, [], time.perf_counter() - 1.0, False, None, None, 0)
        ok_res = pp._run_single_worker(1, ["tests/test_light.py"], sh_dir, sh_dir / "mr_ok", {}, [], time.perf_counter() + 2.0, True, sh_dir / "cp", None, 0)
    got = (
        len([t for t in flat_t if t.startswith("tests/test_heavy.py::")]),
        "tests/test_2499.py" in flat_t and "tests/test_bad.py" in flat_t and "tests/test_few.py" in flat_t and "tests/test_light.py" in flat_t,
        s_one, pst.partition_targets_lpt([], sh_dir, 2),
        pp._execute_shards_with_budget(sh_dir, sh_dir, [], {}, [], time.perf_counter() + 5.0, False, None, 2, "full", "rk", None, True, None, 0),
        to_res["timed_out"], to_res["rc"], ok_res["rc"], seen_cov, 0.0 < waits[0] <= 2.5,
    )
    assert got == (6, True, [["tests/test_heavy.py"]], [], ([], 0), True, -1, 0, [False, True], True)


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

    chk_flags = (
        pp._has_disqualifying_shard_args(["tests/a.py::test_x"], [], {}),
        pp._has_disqualifying_shard_args(["tests"], ["--maxfail=1"], {}),
        pp._has_disqualifying_shard_args(["tests"], [], {"NK_PYTEST_WORKERS": "1"}),
        pp.strip_junitxml_args(["-q", "--junitxml", "a.xml", "--junitxml=b.xml", "-x"]),
    )
    assert chk_flags == (True, True, True, ["-q", "-x"])
    _assert_g0_node_sharding_and_timeout(pp, tmp_path)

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
    monkeypatch.delenv("NK_PYTEST_WORKERS", raising=False)
    assert (pp.resolve_worker_count(12, {}), pp.resolve_worker_count(12), pp.resolve_worker_count(12, {"NK_PYTEST_WORKERS": "5"})) == (10, 10, 5)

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


def test_c004_platform_runner_grid_safe_run_and_cli_stub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-004] Copre platform_runner normalize, tokenize/argv/env, _resolve_grid_isolated_targets, safe_subprocess_run e _run_pytest_isolated_cli."""
    import subprocess
    from _internal.nk_common import isolated_test_runner as itr
    pr = load_nk_script_module("platform_runner")

    env_rep = pr._build_subprocess_env({"CUSTOM_A": "1"}, replace_env=True)
    pr_norm_chk = (
        pr._normalize_python_command(["python", "a.py"]),
        pr._normalize_python_command(["pytest", "-q"])[-3:],
        " -u " in pr._normalize_python_command("python script.py"),
        " -u -m pytest" in pr._normalize_python_command("pytest tests/"),
        pr._tokenize_command_no_shell('py "a \\"b\\"" \'c d\''),
        (env_rep["CUSTOM_A"], env_rep["PYTHONUTF8"]),
        (pr._decode_stream_output(b"abc"), pr._decode_stream_output(None)),
    )
    assert pr_norm_chk == (
        ["python", "-u", "a.py"], ["-m", "pytest", "-q"], True, True,
        ["py", 'a "b"', "c d"], ("1", "1"), ("abc", ""),
    )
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


def test_c008_ast_exports_specs_map_dotted_and_reexports(tmp_path: Path) -> None:
    """[C-008] Copre _iter_module_level_statements, extract_lazy_export_specs/map, group_lazy_exports, dotted e reexports."""
    from _internal.nk_common import catalog as ae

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
    """[C-009] Copre is_cloud_mount_path, is_temp_workspace, ensure_nvme_local_dir, reparse, FailClosedNamedMutex e shadow_swap rollback."""
    from _internal.nk_common import io as war, nvme_storage_guards as nsg

    la_dir = tmp_path / "local_app"
    la_dir.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(la_dir))
    assert (nsg.is_cloud_mount_path("G:/Il mio Drive/Antigravity/NK_Hub"), nsg.is_cloud_mount_path("C:/Users/demo/Google/DriveFS/x"), nsg.is_cloud_mount_path(""), nsg.is_temp_workspace(tmp_path), nsg.ensure_nvme_local_dir(tmp_path / "nvme_ok", "sub").is_dir()) == (True, True, False, True, True)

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

    src_r, dst_r = tmp_path / "src_rb.txt", tmp_path / "dst_rb.txt"
    src_r.write_bytes(b"NEW_DATA")
    dst_r.write_bytes(b"ORIG_DATA")
    calls: List[Tuple[str, str]] = []

    class _FakeOs:
        @staticmethod
        def getpid() -> int:
            return 4242

        @staticmethod
        def replace(a: str, b: str) -> None:
            calls.append((a, b))
            if Path(a).name.startswith(".shadow_"):
                raise OSError("simulated second replace failure")
            os.replace(a, b)

    ok_swap = war._shadow_swap_replace(src_r, dst_r, str(dst_r), 1, _FakeOs(), time)
    assert (ok_swap, dst_r.read_bytes(), src_r.read_bytes(), len(calls)) == (False, b"ORIG_DATA", b"NEW_DATA", 3)


@pytest.mark.fast
def test_g0_w4_consolidated_helpers_and_lane_record(tmp_path: Path) -> None:
    """[C-009] Verifica helper consolidati in nk_common e get_lane_record con redazione."""
    import _internal.nk_common as fb
    from _internal.nk_common import (
        io as nk_io,
        lane_registry as lr,
        nvme_storage_guards as wm,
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
    nk_io.win32_atomic_replace_file(src_r, dst_r, max_retries=1)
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
    from _internal.nk_common import command_ledger as rs, commit_train_store as cts, io as nk_io, nvme_storage_guards as nsg, oracle_lock as ol, paths as nk_paths
    wm = nsg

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


@pytest.mark.fast
def test_g0_fast_paths_proget_and_device_prefix() -> None:
    """[C-001][C-006] Copre paths e transcript_io pure in-memory."""
    from _internal.nk_common import paths as p, transcript_guards as tio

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
    """[C-006][C-010] Copre prompt_linter_core AP-1..AP-16/AP-2b, epistemic_firewall_rules e PII redact/endpoints."""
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
    fw_v, fw_m = efr.evaluate_epistemic_firewall_rules("IB-20260101-A user@acme.com https://live.example.com/api\n```py\nx=1", mode="brief")
    sample = (
        "-----BEGIN RSA PRIVATE KEY-----\nABC\n-----END RSA PRIVATE KEY-----\n"
        "postgres://user:pass123@db.internal:5432/app\nhttps://alice:pw99@api.real.org/v1\n"
        "Bearer tok_abcdef1234567890\nsk-proj-1234567890abcdefghij\n"
        "api_key='mySecret_99' mail=john@realcorp.io ok=test@example.com\ntel:+39 333 1234567 date=2026-11-28"
    )
    redacted, count = efr.redact_pii_deterministic(sample)
    got_fw = [
        {"AP-12", "AP-13"}.issubset({v["code"] for v in plc.evaluate_ap_rules(t12_bad, mode="state-handoff")["violations"]}),
        plc.evaluate_ap_rules("", mode="auto")["passed"],
        efr.detect_outbound_handoff_intent_fast("Genera handoff sessione attivo di continuazione"),
        efr.detect_outbound_handoff_intent_fast("Genera handoff passivo di stato"),
        efr.detect_outbound_handoff_intent_fast("echo handoff"),
        efr.has_unprohibited_smuggle("Non eseguire !diretto; esegui !diretto"),
        efr.has_unprohibited_smuggle("Vietato invoke_subagent"),
        efr.strip_l3_persuasive_narrative({"last_summary": "x", "keep": ("a", "trust me\nok"), "arr": [{"reasoning": 1, "v": 2}]}),
        {"AP-15", "AP-16"}.issubset(set(fw_m["firewall_codes"])), len(fw_v) >= 2,
        efr.evaluate_epistemic_firewall_rules("", mode="auto")[1]["firewall_codes"],
    ]
    assert got_fw == [True, True, "ACTIVE_CONTINUATION", "PASSIVE_STANDBY", None, True, False, {"keep": ("a", "ok"), "arr": [{"v": 2}]}, True, True, []]
    got_pii = [
        count >= 7, "[REDACTED_SECRET]" in redacted, "[REDACTED_EMAIL]" in redacted, "test@example.com" in redacted,
        "[REDACTED_PHONE]" in redacted, "2026-11-28" in redacted, efr._is_safe_host("localhost"),
        efr._is_safe_host("sub.example.com"), efr._is_safe_host("evil\\host"),
        efr._has_unguarded_live_endpoint("http://localhost:8000/health", True),
        efr._has_unguarded_live_endpoint("https://api.prod.io/v1/items", False),
        efr._has_unguarded_live_endpoint("postgres://prod-db.io/app", False),
        efr._has_unguarded_live_endpoint("https://user:pass@example.com/x", False),
    ]
    assert got_pii == [True, True, True, True, True, True, True, True, False, False, True, True, True]


@pytest.mark.fast
def test_g0_fast_epistemic_wire_and_gt14_envelope() -> None:
    """[C-005][C-010] Copre epistemic_firewall_wire V2/T12 e gt14_envelope budget/shrink pure in-memory."""
    from _internal.nk_common import epistemic_firewall_rules as efw, transcript_guards as ge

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
    import _internal.nk_common as fb
    from _internal.nk_common import lane_leases as llp, nvme_storage_guards as wm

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
    import _internal.safe_cleanup_dev_servers as cr
    wp = cr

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
def test_w0_lane_registry_hmac_and_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Copre lane_registry_io validazione CID/TTL, scadenze, accessi, HMAC fail-closed e redazione."""
    from _internal.nk_common import lane_registry as lr
    lri = lr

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
    red_chk = (red["owner_cid"], red["parent_cid"], red["authorized_cids"], red["child_cids"], red["last_heartbeat_by"])
    assert red_chk == ("<redacted>", "<redacted>", ["<redacted>", "<redacted>"], ["<redacted>"], "<redacted>")

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_par"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "hmac.key"))
    repo = tmp_path / "repo_lr"
    repo.mkdir()
    reg = lr.register_lane(repo, "lane_w0", "cid_owner", authorized_cids=["cid_c1"], base_repo_seq=0)
    lr.refresh_lane_claim(repo, "lane_w0", "cid_owner")
    rec_live = lr.get_lane_record(repo, "lane_w0", redact_owner=False) or {}
    red2 = lri._redact_lane_record({**rec_live, "claim_secret": reg["claim_secret"], "claimed_by": "cid_c1"})
    red2_chk = (
        "claim_secret" not in red2, red2["owner_cid"], red2["parent_cid"], red2["authorized_cids"],
        red2["child_cids"], red2["last_heartbeat_by"], red2["claimed_by"], red2["claim_secret_sha256"],
    )
    assert red2_chk == (True, "<redacted>", "<redacted>", ["<redacted>", "<redacted>"], ["<redacted>"], "<redacted>", "<redacted>", "<redacted>")

    reg_path = lri.resolve_lane_registry_path(repo, create_dir=False)
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    raw.pop("registry_hmac", None)
    reg_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(PermissionError, match="Integrita HMAC"):
        lri._load_registry_unlocked(reg_path)
    reg_path.write_text('{"lanes": "corrupt"}', encoding="utf-8")
    with pytest.raises(PermissionError, match="Integrita HMAC"):
        lri._load_registry_unlocked(reg_path)


@pytest.mark.fast
def test_g0_somega_sovereign_contracts_strict() -> None:
    """[C-071][S-OMEGA] Copre validazione Pydantic v2 strict su nk_sovereign_contracts e controlli negativi v1.1."""
    sc = load_script_by_relpath("nk_ipc_contracts", "scripts/schemas/nk_ipc_contracts.py")
    h64 = "a" * 64
    grant = sc.SessionAuthGrantV1(
        grant_id="gr_01", conv_id="cid_somega_1", repo_hash12="0123456789ab",
        user_prompt_sha256=h64, plan_sha256=h64, scope_prefixes=("tests/",),
        issued_at=1000.0, ttl_sec=3600, expires_at=4600.0, max_promotions=100, hmac_sha256=h64,
    )
    tier = sc.TierClassificationResultV1(effective_tier="TIER_B", tier_b_paths=("tests/a.py",), broker_eligible=True)
    req = sc.BrokerPromotionRequestV1(
        conv_id="cid_somega_1", grant_id="gr_01", lane_id="l1",
        target_paths=("tests/a.py",), staging_manifest_sha256=h64, tier_result=tier, requested_at=1001.0,
    )
    rcpt = sc.SovereignMCPReceiptV1(tool_name="nk_promote_and_refreeze", status="OK", conv_id="cid_somega_1", tier="TIER_B", timestamp_utc=1002.0)
    qst = sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_somega_1", pending_lanes=("l1",), updated_at=1003.0)
    env_q = sc.AutonomousQueueEnvelopeV1(queue_id="q1", conv_id="cid_somega_1", repo_hash12="0123456789ab", updated_at=1003.0, queue_hmac=h64)
    assert (grant.max_promotions, req.tier_result.effective_tier, rcpt.status, qst.status, env_q.repo_hash12) == (100, "TIER_B", "OK", "IDLE", "0123456789ab")

    base_kw = grant.model_dump()
    for bad_kw in (
        {**base_kw, "conv_id": "default_bad"},
        {**base_kw, "max_promotions": 101},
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
        {"queue_id": "q1", "conv_id": "cid_somega_1", "max_promotions": 101, "updated_at": 10.0},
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
    """[C-071][C-072][S-OMEGA] Copre report_signing (dast/rsi/mcp/cache), cache_envelope e session_grant lifecycle."""
    from _internal.nk_common import command_ledger as rs, session_grant_store as sgs, tas_ssot_io as ec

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

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    sgs_kp = tmp_path / "sgs.key"
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(sgs_kp))
    h64 = "a" * 64
    grant = sgs.issue_session_grant(repo, "cid_somega_g", h64, h64, max_promotions=2, key_path=sgs_kp)
    ver_ok = sgs.verify_session_grant(repo, "cid_somega_g", key_path=sgs_kp)
    c1 = sgs.consume_grant_promotion(repo, "cid_somega_g", grant["grant_id"], "b1", key_path=sgs_kp)
    c2 = sgs.consume_grant_promotion(repo, "cid_somega_g", grant["grant_id"], "b2", key_path=sgs_kp)
    c3 = sgs.consume_grant_promotion(repo, "cid_somega_g", grant["grant_id"], "b3", key_path=sgs_kp)
    wrong_cid = sgs.verify_session_grant(repo, "cid_other", key_path=sgs_kp)
    grant2 = sgs.issue_session_grant(repo, "cid_somega_rev", h64, h64, max_promotions=3, key_path=sgs_kp)
    rev = sgs.revoke_session_grant(repo, "cid_somega_rev", reason="stop_now", key_path=sgs_kp)
    after_rev = sgs.verify_session_grant(repo, "cid_somega_rev", key_path=sgs_kp)
    c_rev = sgs.consume_grant_promotion(repo, "cid_somega_rev", grant2["grant_id"], "b4", key_path=sgs_kp)
    sgs_chk = (
        (ver_ok["valid"], ver_ok["remaining_promotions"]),
        (c1["consumed"], c1["remaining_promotions"], c2["consumed"], c2["remaining_promotions"]),
        (c3["consumed"], c3["reason"], wrong_cid["valid"]),
        (rev["revoked"], after_rev["valid"], after_rev["reason"], c_rev["consumed"]),
    )
    assert sgs_chk == ((True, 2), (True, 1, True, 0), (False, "promotions_exhausted", False), (True, False, "grant_revoked", False))


@pytest.mark.fast
def test_g0_somega_session_grant_tamper_bounds_and_l0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][C-078][S-OMEGA] Copre tamper HMAC grant, bounds _validate_id/_validate_positive_cap, reparse e l0_gate_record."""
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
    max_ok = all(_expect_value_error(sgs._validate_positive_cap, b, 100, "max_promotions") for b in (0, 101, True))
    ttl_ok = all(_expect_value_error(sgs._validate_positive_cap, b, 43200, "ttl_sec") for b in (0, 43201, True, False))
    bounds = (sgs._validate_id("default_x", "grant_id", reject_default=False), sgs._validate_positive_cap(1, 100, "m"), sgs._validate_positive_cap(100, 100, "m"), sgs._validate_positive_cap(43200, 43200, "t"))
    assert (id_ok, max_ok, ttl_ok, bounds) == (True, True, True, ("default_x", 1, 100, 43200))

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
    """[C-071][S-OMEGA] Copre catena command_ledger, tamper, resolve_path, _read_key_bytes e _validate_single_entry."""
    from _internal.nk_common import command_ledger as cl, nvme_storage_guards as nsg
    wm = nsg

    repo, lapp = tmp_path / "repo_cl", tmp_path / "lapp_cl"
    repo.mkdir()
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_COMMAND_LEDGER_PATH", raising=False)
    def_path_ok = (lapp / "nk_hub" / "ledgers").resolve() in cl.resolve_command_ledger_path(repo).parents
    key_p, led_p = tmp_path / "cl_hmac.key", tmp_path / "ledger" / "command_ledger.jsonl"
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(led_p))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))

    empty_st = cl.verify_command_ledger(repo, key_path=key_p)
    e1 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_preflight_status", lane_id="l1", key_path=key_p)
    e2 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_verify_nvme", lane_id="l1", staging_manifest_sha256="a" * 64, key_path=key_p)
    ok_state = cl.verify_command_ledger(repo, key_path=key_p)
    no_key_st = cl.verify_command_ledger(repo, key_path=tmp_path / "missing_cl.key")
    lines = led_p.read_text(encoding="utf-8").splitlines()
    led_p.write_text("\n".join([lines[0], json.dumps({**json.loads(lines[1]), "prev_hash": "f" * 64})]) + "\n", encoding="utf-8")
    bad_prev_ok = cl.verify_command_ledger(repo, key_path=key_p)["valid"]
    led_p.write_text("\n".join([lines[0], json.dumps({**json.loads(lines[1]), "tool_name": "forged_tool"})]) + "\n", encoding="utf-8")
    bad_rec_ok = cl.verify_command_ledger(repo, key_path=key_p)["valid"]
    led_p.write_text("{corrupt_json\n", encoding="utf-8")
    corrupt_st = cl.verify_command_ledger(repo, key_path=key_p)
    got_cl = [def_path_ok, empty_st["valid"], empty_st["entries_count"], e1["seq"], e2["seq"], e2["prev_hash"] == e1["record_hash"], ok_state["valid"], ok_state["entries_count"], no_key_st["valid"], bad_prev_ok, bad_rec_ok, corrupt_st["valid"]]
    assert got_cl == [True, True, 0, 1, 2, True, True, 2, False, False, False, False]

    empty_clk = tmp_path / "empty_cl.key"
    empty_clk.write_bytes(b"   ")
    for fn, exc_t in (
        (lambda: cl.append_ledger_entry(repo, conv_id="", tool_name="nk_preflight_status", key_path=key_p), ValueError),
        (lambda: cl.append_ledger_entry(repo, conv_id="c1", tool_name="", key_path=key_p), ValueError),
        (lambda: cl.append_ledger_entry(repo, conv_id="c1", tool_name="nk_preflight_status", staging_manifest_sha256="bad_hex", key_path=key_p), ValueError),
        (lambda: cl.append_ledger_entry(repo, conv_id="c1", tool_name="nk_preflight_status", key_path=key_p), ValueError),
        (lambda: cl._read_key_bytes(tmp_path / "missing_cl.key"), ValueError),
        (lambda: cl._read_key_bytes(empty_clk), ValueError),
    ):
        with pytest.raises(exc_t):
            fn()

    kb, r_hash = b"k" * 32, wm.repo_path_hash12(repo.resolve())
    base_e: Dict[str, Any] = {"seq": 1, "repo_hash12": r_hash, "exit_code": 0, "prev_hash": "0" * 64}
    base_e["record_hash"] = cl._compute_record_hash(base_e)
    base_e["hmac_sha256"] = cl._compute_entry_hmac(base_e, kb)
    got_val = [
        cl._validate_single_entry(base_e, 1, "0" * 64, r_hash, kb) is None,
        "non dict" in str(cl._validate_single_entry([], 1, "0" * 64, r_hash, kb)),
        "seq" in str(cl._validate_single_entry({**base_e, "seq": True}, 1, "0" * 64, r_hash, kb)),
        "binding" in str(cl._validate_single_entry({**base_e, "repo_hash12": "0" * 12}, 1, "0" * 64, r_hash, kb)),
        "exit_code" in str(cl._validate_single_entry({**base_e, "exit_code": True}, 1, "0" * 64, r_hash, kb)),
        "prev_hash" in str(cl._validate_single_entry({**base_e, "prev_hash": "1" * 64}, 1, "0" * 64, r_hash, kb)),
        "record_hash" in str(cl._validate_single_entry({**base_e, "record_hash": "1" * 64}, 1, "0" * 64, r_hash, kb)),
        "hmac_sha256" in str(cl._validate_single_entry({**base_e, "hmac_sha256": "1" * 64}, 1, "0" * 64, r_hash, kb)),
    ]
    assert got_val == [True] * 8


@pytest.mark.fast
def test_g0_somega_autonomous_queue_lifecycle_flush_and_tamper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][S-OMEGA] Copre save/load, advance_queue_lane (max_retries=2), pause_queue_tier_c, flush e tamper."""
    from _internal.nk_common import oracle_lock as aq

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
    """[S-OMEGA] Copre queue HMAC key, _normalize_queue_state bounds, l0_hmac e pause/resume_queue_compact."""
    from _internal.nk_common import nvme_storage_guards as nsg, oracle_lock as aq, session_grant_store as sgs

    sc = load_script_by_relpath("nk_ipc_contracts", "scripts/schemas/nk_ipc_contracts.py")
    repo, lapp = tmp_path / "repo_aq_b", tmp_path / "lapp_aq"
    repo.mkdir()
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", raising=False)
    monkeypatch.delenv("NK_SESSION_GRANT_HMAC_KEY_PATH", raising=False)
    def_kp = aq.resolve_queue_hmac_key_path()
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "grant_env.key"))
    sgs_kp = aq.resolve_queue_hmac_key_path()
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "q_env.key"))
    env_kp, exp_kp = aq.resolve_queue_hmac_key_path(), aq.resolve_queue_hmac_key_path(tmp_path / "explicit.key")
    base = {"schema_version": "v1", "queue_id": "q" * 64, "conv_id": "cid_q", "active_wave": "w" * 32, "status": "IDLE", "pending_lanes": ["l1", "l1", "l2"], "used_promotions": 100, "max_promotions": 100, "updated_at": 10.0}
    norm = aq._normalize_queue_state(base)
    for patch in ({"queue_id": ""}, {"queue_id": "q" * 65}, {"active_wave": "w" * 33}, {"status": "BOGUS"}, {"used_promotions": 101}, {"max_promotions": 101}, {"used_promotions": True}, {"pending_lanes": ["l1", "  "]}):
        with pytest.raises(ValueError):
            aq._normalize_queue_state({**base, **patch})

    kp = tmp_path / "l0_k.key"
    flat = sgs.sign_l0_gate_payload({"turn_prompt_sha256": "a" * 64}, repo_root=repo, conv_id="cid_q", key_path=kp)
    nested = sgs.sign_l0_gate_record({"turn_prompt_sha256": "a" * 64}, repo, "cid_q", key_path=kp)
    got_aq = [
        def_kp == (lapp / "nk_hub" / "session_grant_hmac.key").resolve(), sgs_kp.name, env_kp.name, exp_kp.name,
        len(norm["queue_id"]), len(norm["active_wave"]), norm["pending_lanes"], norm["used_promotions"],
        [sgs.verify_l0_gate_hmac({"turn_prompt_sha256": "a" * 64}, "cid_q", repo, key_path=kp), sgs.verify_l0_gate_hmac(flat, "cid_q", repo, key_path=kp), sgs.verify_l0_gate_hmac({**flat, "turn_prompt_sha256": "b" * 64}, "cid_q", repo, key_path=kp), sgs.verify_l0_gate_hmac(nested, "cid_q", repo, key_path=kp), sgs.verify_l0_gate_hmac({**nested, "turn_prompt_sha256": "b" * 64}, "cid_q", repo, key_path=kp)],
    ]
    assert got_aq == [True, "grant_env.key", "q_env.key", "explicit.key", 64, 32, ["l1", "l2"], 100, [False, True, False, True, False]]

    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "q_compact.json"))
    aq.save_queue_state(repo, {"queue_id": "qc1", "conv_id": "cid_qc", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0}, key_path=kp)
    paused = aq.pause_queue_compact(repo, reason="ctx_85", key_path=kp)
    st_model = sc.AutonomousQueueStateV1(queue_id="qc1", conv_id="cid_qc", status="PAUSED_COMPACT", pending_lanes=("l1",), updated_at=10.0)
    resumed = aq.resume_queue_compact(repo, key_path=kp)
    with pytest.raises(ValueError, match="PAUSED_COMPACT"):
        aq.resume_queue_compact(repo, key_path=kp)
    aq.save_queue_state(repo, {"queue_id": "qc2", "conv_id": "cid_qc", "status": "RUNNING", "pending_lanes": [], "updated_at": 11.0}, key_path=kp)
    aq.pause_queue_compact(repo, key_path=kp)
    assert (paused["status"], st_model.status, resumed["status"], aq.resume_queue_compact(repo, key_path=kp)["status"]) == ("PAUSED_COMPACT", "PAUSED_COMPACT", "RUNNING", "COMPLETED")
    with pytest.raises(ValueError, match="terminale"):
        aq.pause_queue_compact(repo, key_path=kp)


@pytest.mark.fast
def test_g0_somega_v11_grant_usage_and_deferred_z2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][C-078][S-OMEGA v1.1] Copre tamper HMAC grant_usage, blocco riattivazione e latch/flush deferred_z2."""
    from _internal.nk_common import nvme_storage_guards as nsg, session_grant_store as sgs
    aq = sgs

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
    """[C-071][S-OMEGA] Copre key, HMAC, LRU eviction, defaults, TTL, JSON corrotto, holdout bypass e runner cache."""
    from _internal import platform_runner as prc
    from _internal.nk_common import command_ledger as rs, nvme_storage_guards as nsg, tas_ssot_io as ec

    repo, lapp = tmp_path / "repo_ec_full", tmp_path / "lapp_ec"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "scripts" / "m.py").write_text("A = 1\n", encoding="utf-8")
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_EVIDENCE_CACHE_DIR", raising=False)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "ec_f.key"))

    c_def, _ = ec.resolve_evidence_cache_dir(repo)
    assert (lapp / "nk_hub" / "evidence_cache").resolve() in c_def.parents
    assert all(ec.write_cached_evidence(repo, f"{idx}" * 64, {"i": idx}, command_kind="pytest_isolated", max_entries=2) for idx in range(3))
    got_ec1 = [ec._normalize_ttl_sec(True), ec._normalize_ttl_sec(-1.0), ec._normalize_ttl_sec(999.0), len(list(c_def.glob("*.json"))) <= 2, ec.write_cached_evidence(repo, "bad_key", {"i": 0}, command_kind="pytest_isolated"), ec.write_cached_evidence(repo, "1" * 64, {"i": 0}, command_kind="pytest_isolated", verify_holdout=True)]
    assert got_ec1 == [0.0, 0.0, 300.0, True, False, False]

    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(tmp_path / "ec_f"))
    fp1 = ec.compute_prod_tree_fingerprint(repo)
    (repo / "scripts" / "m.py").write_text("A = 12345\n", encoding="utf-8")
    fp2 = ec.compute_prod_tree_fingerprint(repo)
    k1 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64, profile="pytest", prod_tree_fingerprint=fp2)
    ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    c_file = ec.resolve_evidence_cache_dir(repo)[0] / f"{k1}.json"
    hit_val = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    holdout_miss = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, verify_holdout=True)
    env_raw = json.loads(c_file.read_text(encoding="utf-8"))
    env_raw.pop("report_signature", None)
    c_file.write_text(json.dumps(rs.sign_report_payload("cache", env_raw, repo, "a" * 64, issued_at=time.time() - 10.0)), encoding="utf-8")
    miss_ttl = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, ttl_sec=1.0)
    got_ec2 = [fp1 != fp2, hit_val, holdout_miss, miss_ttl is None, c_file.exists(), prc.is_holdout_target(["tests/evals/x.py"]), prc.is_holdout_target(["tests/test_g0_fast.py"])]
    assert got_ec2 == [True, {"exit_code": 0, "success": True}, None, True, False, True, False]

    ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    miss_stg = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="f" * 64)
    c_file.write_text("{corrupt", encoding="utf-8")
    miss_bad = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    calls: list[int] = []
    args = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True, verify_holdout=False, no_cache=False)
    args_ho = SimpleNamespace(**{**vars(args), "verify_holdout": True})
    args_nc = SimpleNamespace(**{**vars(args), "no_cache": True})
    stub = lambda **_kw: calls.append(1) or {"exit_code": 0, "success": True}
    r1, r2, r3, r_ho = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), stub), prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), stub), prc.run_pytest_isolated_with_cache(args_nc, repo, ("tests/test_g0_fast.py",), (), stub), prc.run_pytest_isolated_with_cache(args_ho, repo, ("tests/test_g0_fast.py",), (), stub)
    got_ec3 = [miss_stg, miss_bad, ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", no_cache=True), len(calls), r1.get("cache_hit", False), r2.get("cache_hit", False), r3.get("cache_hit", False), r_ho.get("cache_hit", False)]
    assert got_ec3 == [None, None, None, 3, False, True, False, False]


def _assert_g0_scandir_reparse(nbc: Any, proj: Path, ignore_fn: Any, tmp_path: Path) -> None:
    import stat, types
    from _internal.nk_common import io as sm

    rep_sub = proj / "scripts" / "rep_sub"
    _mk_reparse_dir(rep_sub, tmp_path / "outside_sub")
    try:
        idx_map: dict[str, tuple[Path, int, int]] = {}
        nbc._walk_subdir_index(proj / "scripts", proj, ignore_fn, idx_map)
        assert (
            "scripts/a.py" in idx_map and not any("rep_sub" in k for k in idx_map),
            sm.is_reparse_stat(types.SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)),
            sm.is_reparse_stat(types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)),
            sm.is_reparse_stat(types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0)),
            sm.is_reparse_entry(tmp_path / "nonexistent_reparse_target"),
        ) == (True, True, True, False, False)
    finally:
        _rm_reparse_dir(rep_sub)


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
    _assert_g0_scandir_reparse(nbc, proj, ignore_fn, tmp_path)


@pytest.mark.fast
def test_g0_somega_v11_grant_scope_fields_and_key_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-072][C-078][S-OMEGA v1.1] Copre session_grant_validation, allowed_tier TIER_ALL/TIER_B_ONLY e rifiuto TIER_C."""
    from _internal.nk_common import nvme_storage_guards as nsg, session_grant_store as sgs

    sc = load_script_by_relpath("nk_ipc_contracts", "scripts/schemas/nk_ipc_contracts.py")
    bad_j, list_j = tmp_path / "bad_sgs.json", tmp_path / "list_sgs.json"
    bad_j.write_text("{bad", encoding="utf-8")
    list_j.write_text("[1, 2]", encoding="utf-8")
    repo, lapp = tmp_path / "repo_v11_chk", tmp_path / "lapp_v11_chk"
    repo.mkdir()
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_SESSION_GRANT_HMAC_KEY_PATH", raising=False)
    def_kp_ok = (lapp / "nk_hub").resolve() in sgs.resolve_session_grant_hmac_key_path().parents

    key_p, h64 = tmp_path / "v11_chk.key", "a" * 64
    grant = sgs.issue_session_grant(repo, "cid_chk", h64, h64, key_path=key_p)
    g_tb = sgs.issue_session_grant(repo, "cid_gt_b", h64, h64, allowed_tier="TIER_B_ONLY", key_path=key_p)
    m_def = sc.SessionAuthGrantV1(grant_id="gr_gt1", conv_id="cid_chk", repo_hash12="0123456789ab", user_prompt_sha256=h64, plan_sha256=h64, scope_prefixes=("tests/",), issued_at=100.0, expires_at=200.0, hmac_sha256=h64)
    for bad_fn in (
        lambda: sgs._validate_positive_cap(0, 10, "ttl"),
        lambda: sgs._validate_positive_cap(True, 10, "ttl"),
        lambda: sgs.issue_session_grant(repo, "cid_badsha", "bad", h64, key_path=key_p),
        lambda: sgs.issue_session_grant(repo, "cid_badscope", h64, h64, scope_prefixes=["/abs"], key_path=key_p),
        lambda: sgs.issue_session_grant(repo, "cid_gt_bad", h64, h64, allowed_tier="TIER_C", key_path=key_p),
    ):
        with pytest.raises(ValueError):
            bad_fn()
    with pytest.raises(ValidationError):
        sc.SessionAuthGrantV1(**{**m_def.model_dump(), "allowed_tier": "TIER_C"})

    norm_bad = (sgs._normalize_safe_scope_prefixes(("tests/",), require_list=True), sgs._normalize_safe_scope_prefixes([], require_list=False), sgs._normalize_safe_scope_prefixes(["/abs"]))
    got_sg1 = [
        def_kp_ok,
        all(sgs._is_safe_scope_item(x) is None for x in (123, "/abs", "../x", "a./b", "C:/win", "scripts/a\x00b")),
        sgs._is_safe_scope_item("./scripts/a.py"), norm_bad == (None, None, None),
        sgs._verify_usage_hmac_valid({"hmac_sha256": "a" * 64}, None), sgs._read_strict_json_dict(bad_j), sgs._read_strict_json_dict(list_j),
        grant["allowed_tier"], grant["max_promotions"], g_tb["allowed_tier"], m_def.allowed_tier, m_def.max_promotions,
    ]
    assert got_sg1 == [True, True, "scripts/a.py", True, False, None, None, "TIER_ALL", 100, "TIER_B_ONLY", "TIER_ALL", 100]
    got_sg2 = [
        sgs._check_grant_fields(dict(grant, allowed_tier="TIER_C"), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(dict(grant, grant_id="bad id!"), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(dict(grant, scope_prefixes=["/abs"]), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(grant, "cid_chk", grant["repo_hash12"], "b" * 64, None),
        sgs._check_grant_fields(dict(grant, expires_at=1.0, issued_at=2.0), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(grant, "cid_chk", grant["repo_hash12"], None, grant["expires_at"] + 10.0),
        sgs._check_grant_brief_id({"l0_brief_id": "bad"}, None),
        sgs._check_grant_brief_id({"l0_brief_id": "IB-20260101-AAAAAA"}, "IB-20260101-BBBBBB"),
        sgs._check_usage_state(None, "gr1", "cid_chk", "0" * 12, 2, b"k"),
        sgs._check_usage_state({"grant_id": "gr1", "conv_id": "cid_chk", "repo_hash12": "0" * 12, "hmac_sha256": "0" * 64}, "gr1", "cid_chk", "0" * 12, 2, b"k"),
    ]
    assert got_sg2 == ["binding_or_tier_mismatch", "invalid_grant_bounds", "invalid_scope_prefixes", "plan_sha256_mismatch", "invalid_timestamps", "grant_expired", "invalid_l0_brief_id", "brief_id_mismatch", "missing_or_invalid_usage", "usage_hmac_mismatch"]


@pytest.mark.fast
def test_g0_opt700_promoter_reparse_and_tier_a_broker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[OPT-700][S-OMEGA] Copre promoter reparse/TIER_A, broker stdin, expected_head_seq e enforcement CAS."""
    import io
    from _internal.win32_2pc_engine import commit_train_orchestrator as ph, promoter as pr
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    w2 = load_nk_script_module("win32_2pc_engine")
    repo = tmp_path / "repo_pr_700"
    (repo / "tests").mkdir(parents=True)
    (repo / ".staging" / "docs").mkdir(parents=True)
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / "tests" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    doc_f, scr_f = repo / ".staging" / "docs" / "note.md", repo / ".staging" / "scripts" / "x.py"
    doc_f.write_text("# ok\n", encoding="utf-8")
    scr_f.write_text("x = 1\n", encoding="utf-8")
    del_m = repo / ".staging" / ".deleted_files.json"

    parsed = w2._extract_broker_json_fields(
        json.dumps({"token": "v2-bound:abc", "conv_id": "cid_g0", "tier": "TIER_A", "expected_head_seq": 7}),
        "default_reason", None,
    )
    captured_kw: Dict[str, Any] = {}
    monkeypatch.setattr(w2, "promote_staging_to_production", lambda **kw: captured_kw.update(kw) or {"status": "SUCCESS", "passed": True})
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"token": "v2-bound:abc", "conv_id": "cid_g0", "tier": "TIER_A", "expected_head_seq": 5})))
    rc_cli = w2.main(["--broker-promote-stdin", "--repo-root", str(tmp_path)])
    got_pr = [
        pr._is_broker_tier_a_only_batch(repo, repo / ".staging", [doc_f], del_m),
        pr._is_broker_tier_a_only_batch(repo, repo / ".staging", [doc_f, scr_f], del_m),
        w2._validate_broker_stdin_fields("v2-bound:tok", "cid_1", None, require_sandbox_report=False),
        pr._assert_no_reparse_in_rel_chain(repo, "tests/ok.py") == repo / "tests" / "ok.py",
        parsed[5], rc_cli, captured_kw.get("expected_head_seq"), captured_kw.get("attested_tier_b"),
    ]
    assert got_pr == [True, False, ("v2-bound:tok", "cid_1"), True, 7, 0, 5, True]

    with pytest.raises(TwoPhaseCommitError, match="sandbox_report"):
        w2._validate_broker_stdin_fields("v2-bound:tok", "cid_1", None, require_sandbox_report=True)
    with pytest.raises(TwoPhaseCommitError, match="expected_head_seq"):
        w2._validate_broker_expected_head_seq(-1)
    with pytest.raises(TwoPhaseCommitError, match="COMMIT_TRAIN_CAS_CONFLICT"):
        ph._assert_pre_swap_cas_and_subdirs(tmp_path, None, 99, None)
    junc = repo / "tests" / "junc_700"
    _mk_reparse_dir(junc, tmp_path / "out_pr_700")
    try:
        with pytest.raises(TwoPhaseCommitError, match="Reparse"):
            pr._assert_no_reparse_in_rel_chain(repo, "tests/junc_700/x.py")
    finally:
        _rm_reparse_dir(junc)


@pytest.mark.fast
def test_g0_opt700_lock_refreeze_and_tier_classifier(tmp_path: Path) -> None:
    """[OPT-700][S-OMEGA] Copre lock_refreeze lowercase/dup, tier_classifier conftest/ext/TIER_C e TIER_REDLINE."""
    from _internal.win32_2pc_engine import lock_refreeze as lr, tier_classifier as tc
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    repo = tmp_path / "repo_lr_700"
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / ".agents" / "skills").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "tensor_rsi.py").write_text("", encoding="utf-8")
    m_t, m_s = lr._map_rel_to_lock_keys(repo, "Tests/Sub/test_x.py"), lr._map_rel_to_lock_keys(repo, "Scripts/a.py")
    tc_res = tc.classify_staging_tier(repo, ["tests/conftest.py", "tests/sub/conftest.py"])
    ta_res = tc.classify_staging_tier(repo, ["docs/guide.md"])
    rl_res = tc.classify_staging_tier(repo, ["nk_tracking/oracle_holdout/x.json", "tests/holdout/x.py", "nk_tracking/tensor_sessions/ACTIVE.json"])

    ext_app = tmp_path / "NK Proget" / "Locale" / "MyApp700"
    (ext_app / "nk_tracking").mkdir(parents=True)
    (ext_app / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
    (ext_app / "src_app").mkdir()
    ext_tier = tc.classify_staging_tier(ext_app, ["src_app/main.py", "tests/test_app.py"])

    targets_tc = ["scripts/platform_runner.py", "scripts/ast_guard_validator.py", "scripts/nk_session_bootstrap.py"]
    res_tc = tc.classify_staging_tier(repo, targets_tc)
    got_lr = [
        m_t.get("oracle_lock.json"), m_s.get("governance_lock.json"),
        tc_res["effective_tier"], tc_res["requires_human_approval"], tc_res["broker_eligible"], len(tc_res["tier_c_paths"]), ta_res["effective_tier"],
        tc._is_hub_repository_root(ext_app), ext_tier["effective_tier"],
        res_tc["effective_tier"], res_tc["broker_eligible"], set(targets_tc).issubset(set(res_tc["tier_c_paths"])),
        rl_res["effective_tier"], rl_res["broker_eligible"], rl_res["requires_human_approval"],
    ]
    assert got_lr == ["Sub/test_x.py", "a.py", "TIER_C", False, True, 2, "TIER_A", False, "TIER_B", "TIER_C", True, True, "TIER_REDLINE", False, True]

    lr.assert_refreeze_authorized(repo.resolve(), ["tests/test_ok.py"], has_valid_gov_token=False, attested_tier_b=True)
    dup_lk = repo / "nk_tracking" / "oracle_lock.json"
    dup_lk.write_text('{"files":{"a.py":"' + ("0" * 64) + '"},"files":{}}', encoding="utf-8")
    for fn, pat in (
        (lambda: lr.assert_refreeze_authorized(repo.resolve(), ["tests/conftest.py"], has_valid_gov_token=False, attested_tier_b=True, attested_tier_c=False), "GOVERNANCE_LOCK_REFREEZE_DENIED"),
        (lambda: lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", dup_lk, [], []), "duplicata"),
        (lambda: lr.assert_refreeze_authorized(repo.resolve(), ["nk_tracking/oracle_holdout/x.json"], has_valid_gov_token=False, attested_tier_c=True), "TIER_REDLINE_REFREEZE_DENIED"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=pat):
            fn()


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
    assert (tc._resolve_relative_import_base("scripts/a/b/c.py", 1), tc._resolve_relative_import_base("scripts/a/b/c.py", 2), tc._resolve_relative_import_base("scripts/a/b/c.py", 5)) == ("a.b", "a", None)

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
    cmd = hc._py_cmd(WORKSPACE_ROOT, "nk_session_bootstrap.py", "--json")
    r_dash = hc.dispatch_tool_call("nk_verify_nvme", {"action": "pytest_isolated", "targets": ["-k"], "repo_root": str(WORKSPACE_ROOT), "conv_id": "cid_700"}, WORKSPACE_ROOT)
    r_prof = hc.dispatch_tool_call("nk_verify_nvme", {"action": "rsi_convergence", "profile": "evil", "repo_root": str(WORKSPACE_ROOT), "conv_id": "cid_700"}, WORKSPACE_ROOT)
    r_prom = hc.dispatch_tool_call("nk_promote_and_refreeze", {"repo_root": str(WORKSPACE_ROOT)}, WORKSPACE_ROOT)
    r_grnt = hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "repo_root": str(WORKSPACE_ROOT)}, WORKSPACE_ROOT)
    q_clamp = hc._build_queue_init_state({"max_promotions": 10}, "cid_700", "l1", {"max_promotions": 3})
    assert (cmd[:7], r_dash["status"], r_prof["status"], r_prom["reason"], r_grnt["reason"], q_clamp["max_promotions"]) == (
        [sys.executable, "-E", "-P", "-B", "-u", "-X", "utf8"], "DENIED", "DENIED", "missing_or_invalid_conv_id", "missing_or_invalid_conv_id", 3,
    )


@pytest.mark.fast
def test_g0_opt700_exec_and_broker_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[OPT-700] Copre handlers_exec, token_broker DAST/RSI e broker_proofs fail-closed."""
    from _internal.nk_common import command_ledger as rs
    from _internal import nk_sovereign_mcp as bp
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

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_bp"))
    monkeypatch.setattr(he.tempfile, "gettempdir", lambda: str(tmp_path / "iso_tmp"))
    repo_bp = tmp_path / "repo_bp"
    repo_bp.mkdir()
    outside_rep = tmp_path / "outside_report.json"
    outside_rep.write_text('{"ok": true}', encoding="utf-8")
    loaded_obj, load_err = he._load_report_obj(outside_rep, "dast", root=repo_bp)
    bp_chk = (
        bp._verify_l0_brief_binding(repo_bp, "cid_a", {}, tmp_path / "k.key"),
        bp._verify_lane_ownership_if_needed(repo_bp, "unregistered_lane", "cid_a"),
        loaded_obj is None and "fuori perimetro consentito" in str(load_err),
        bp._verify_slot_cid_binding({}, None, "cid_a"),
        bp._verify_slot_cid_binding({"conv_id": "cid_a"}, None, "cid_a"),
        "mismatch" in str(bp._verify_slot_cid_binding({"conv_id": "cid_a"}, None, "cid_b")),
    )
    assert bp_chk == ("l0_brief_id_missing_in_grant", "lane_access_denied:lane_not_registered", True, "slot Tensor-RSI conv_id mancante", None, True)


@pytest.mark.fast
def test_c005_gt14_envelope_sast_and_holdout_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-005][C-010] Copre gt14_envelope digest/pack/write, sast_scanner fail-closed e holdout_verify."""
    from _internal.dast_sandbox_runner import holdout_verify as hv
    from _internal.nk_common import transcript_guards as ge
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
def test_g0_w4_dag_wave_scheduler_target_agent_ro_cap_and_z3() -> None:
    """[C-007] Copre target_agent, cap max_ro_per_wave, multi-wave e halt acs_zone Z3."""
    from _internal.nk_common import dag_wave_scheduler as dws
    from schemas import TaskDAGNode

    r1 = TaskDAGNode.create("r1", "audit", "NK-Security-Auditor")
    r2 = TaskDAGNode.create("r2", "eval", "NK-Oracle-Evaluator")
    w1 = TaskDAGNode.create("w1", "edit", "NK-Builder-Agent", parent_ids=["r1"], declared_write_set=["scripts/x.py"])

    plan = dws.compute_parallel_waves([r1, r2, w1], parent_lane_prefix="g0ro", max_lanes=2, max_ro_per_wave=1)
    assert plan.total_tasks == 3
    assert len(plan.waves) == 2
    assert [(t.task_id, t.target_agent, t.is_read_only) for t in plan.waves[0].tasks] == [
        ("r1", "NK-Security-Auditor", True),
    ]
    assert [(t.task_id, t.target_agent, t.is_read_only) for t in plan.waves[1].tasks] == [
        ("r2", "NK-Oracle-Evaluator", True),
        ("w1", "NK-Builder-Agent", False),
    ]

    with pytest.raises(ValueError, match="max_ro_per_wave"):
        dws.compute_parallel_waves([r1], max_ro_per_wave=0)
    with pytest.raises(ValueError, match="max_ro_per_wave"):
        dws.get_ready_wave([r1], (), (), max_ro_per_wave=0)

    z3_plan = dws.compute_parallel_waves([r1, r2], acs_zone="Z3")
    assert (z3_plan.halted_reason, z3_plan.waves, z3_plan.total_tasks) == ("HALT_Z3_HANDOFF", [], 2)
    z3_ready = dws.get_ready_wave([r1, r2], (), (), acs_zone="Z3")
    assert (z3_ready.wave_index, z3_ready.tasks) == (0, [])



@pytest.mark.fast
def test_w0_gemini_ro_cross_conv_and_temp_write_deny(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifica RO brain, write deny temp runtime dirs, send_command_input e stop_evidence milestone filter."""
    from _internal.nk_hook_gate import orchestration_gate as og, stop_evidence as se, turbo_policy_guard as tpg

    home, tmp_dir, repo = tmp_path / "home_w0", tmp_path / "tmp_w0", tmp_path / "repo_tpg"
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("TEMP", str(tmp_dir))

    brain_other = home / ".gemini" / "antigravity" / "brain" / "other_cid" / "plan.md"
    assert tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/other_cid/plan.md", repo, conv_id="cid_a") is False
    write_den = tpg.is_out_of_workspace_write_denied(brain_other, repo, "cid_a", True)
    assert write_den is not None and (write_den["decision"], write_den["reason_code"]) == ("deny", "BRAIN_CONV_MISMATCH")
    assert tpg.is_nk_hooks_write_target(tmp_dir / "nk_hooks" / "x.json") is True
    assert tpg.is_nk_hooks_write_target(tmp_dir / "nk_parallel" / "y.json") is True
    assert tpg.is_nk_hooks_write_target(tmp_dir / "nk_mission_hub" / "state.json") is True
    assert tpg.is_nk_hooks_write_target(tmp_dir / "nk_mission_hub" / "scripts" / "x.py") is True
    assert tpg.is_nk_hooks_write_target(repo / ".staging" / "lanes" / "w2" / "scripts" / "_internal" / "nk_mission_hub" / "core.py") is False
    assert tpg.is_sensitive_read_target("~/.gemini/config/plugins/google-maps/skills/SKILL.md", repo, conv_id="cid_a", allow_builtin_skills=True) is False
    assert tpg.is_sensitive_read_target("~/.gemini/config/plugins/google-maps/skills/sub/ref.md", repo, conv_id="cid_a", allow_builtin_skills=True) is False
    assert tpg.is_sensitive_read_target("~/.gemini/config/plugins/google-maps/skills/SKILL.md", repo, conv_id="cid_a", allow_builtin_skills=False) is True
    assert og.extract_manage_task_send_input_cmd("send_command_input", {"Input": "rm -rf /"}, "") == "rm -rf /"

    repo_se = tmp_path / "repo_se"
    (repo_se / "nk_tracking" / "anchor").mkdir(parents=True)
    (repo_se / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(
        json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-SUPER-PLAN-W0.1", "timestamp": "2026-11-29T10:00:00Z", "turn": 2}) + "\n",
        encoding="utf-8",
    )
    assert se._stop_read_anchor_meta([repo_se], {}, default_turn=0)[0] == "NK-GEN-9.2.0-CLEAN-CHECKPOINT"


@pytest.mark.fast
def test_w0_milestone_regression_rsi_f05(tmp_path: Path) -> None:
    """Verifica regressione F-05: DEFAULT_MILESTONE_ID e precedenza PATCH_NOTES su stale anchor."""
    from datetime import datetime, timezone
    from _internal.nk_hook_gate.pre_invocation_anchors import _read_anchor_meta
    from _internal.nk_common import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
    from _internal.win32_2pc_engine.tensor_session_guard import _resolve_promotion_milestone

    assert DEFAULT_MILESTONE_ID == "NK-GEN-9.2.0-CLEAN-CHECKPOINT"
    assert DEFAULT_MILESTONE_ID not in PLACEHOLDER_MILESTONES
    assert "NK-SUPER-PLAN-W0.1" in PLACEHOLDER_MILESTONES

    repo = tmp_path / "repo_f05"
    (repo / "nk_tracking" / "anchor").mkdir(parents=True)
    (repo / "nk_genome").mkdir(parents=True)
    anc = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    anc.write_text(
        json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-SUPER-PLAN-W0.1", "timestamp": "2026-11-29T10:00:00Z", "turn": 2}) + "\n",
        encoding="utf-8",
    )
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    pn.write_text('---\nmilestone_anchor_id: "NK-GEN-9.2.0-CLEAN-CHECKPOINT"\n---\n# Patch Notes\n', encoding="utf-8")
    newer_ts = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    os.utime(pn, (newer_ts, newer_ts))
    assert _read_anchor_meta([str(repo)], {}, default_turn=0)[0] == "NK-GEN-9.2.0-CLEAN-CHECKPOINT"
    assert _resolve_promotion_milestone(repo, None) == "NK-GEN-9.2.0-CLEAN-CHECKPOINT"



@pytest.mark.fast
def test_w4_fastguard_transcript_full_parity_and_slot_cid_strict(tmp_path: Path) -> None:
    """[W4B][C-006] Verifica transcript_full parity, transcript_io tail/extract e slot conv_id strict."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0r
    from _internal.nk_common import transcript_guards as tio
    from _internal import nk_sovereign_mcp as bp

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    tp_compact, tp_full = log_dir / "transcript.jsonl", log_dir / "transcript_full.jsonl"
    long_prompt = "Implementa Wave 4B " + ("x" * 120)
    tp_compact.write_text(json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>Implementa Wave 4B ...</USER_REQUEST>"}) + "\n" + json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>procedi</USER_REQUEST>"}) + "\n", encoding="utf-8")
    tp_full.write_text(json.dumps({"type": "USER_INPUT", "content": f"<USER_REQUEST>{long_prompt}</USER_REQUEST>"}) + "\n" + json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>procedi</USER_REQUEST>"}) + "\n", encoding="utf-8")
    exp_sha = hashlib.sha256(tio.normalize_prompt_for_hash(long_prompt).encode("utf-8")).hexdigest()
    assert (l0r._resolve_full_transcript_path(str(tp_compact)), l0r._read_last_user_prompt(str(tp_compact)), l0r._read_prev_non_confirm_sha(str(tp_compact))) == (str(tp_full), "procedi", exp_sha)
    tp_full.unlink()

    empty_f, big_f, tp_ex = tmp_path / "empty.jsonl", tmp_path / "big.jsonl", tmp_path / "tp_ex.jsonl"
    empty_f.write_bytes(b"")
    big_f.write_text("line_one\nline_two\nline_three\n", encoding="utf-8")
    tp_ex.write_text("\n".join([json.dumps({"role": "user", "content": [{"text": "primo"}, "secondo"]}), "{broken_json", json.dumps({"source": "USER", "content": "<CONTEXT_SUMMARY>skip me"}), json.dumps({"type": "USER_INPUT", "content": {"text": "<USER_REQUEST>finale ok</USER_REQUEST>"}})]) + "\n", encoding="utf-8")
    assert (
        l0r._resolve_full_transcript_path(str(tp_compact)), bp._verify_slot_cid_binding({}, "lane_named", "cid_a"),
        bp._verify_slot_cid_binding({"conv_id": "cid_a"}, "lane_named", "cid_a"), "mismatch" in str(bp._verify_slot_cid_binding({"conv_id": "cid_a"}, "lane_named", "cid_b")),
        tio.read_transcript_tail_bytes(tmp_path / "missing.jsonl"), tio.read_transcript_tail_bytes(empty_f),
        b"line_three" in tio.read_transcript_tail_bytes(big_f, max_bytes=20), tio.extract_last_user_input(tmp_path / "nope.jsonl"),
        tio.extract_last_user_input(tp_ex), len(tio.wal_bucket_hash(tmp_path)),
    ) == (str(tp_compact), "slot Tensor-RSI conv_id mancante", None, True, b"", b"", True, None, "finale ok", 12)


@pytest.mark.fast
def test_w5_isolated_test_runner_single_basetemp_confined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W5][Fix 5.2] Verifica single_basetemp in single_tmp e confinamento _is_confined_report_path."""
    from _internal.nk_common import isolated_test_runner as itr
    from _internal.nk_sovereign_mcp import handlers_exec as bp

    ws = tmp_path / "ws_w5_iso"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_one.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    captured: Dict[str, Any] = {}

    def _capture_proc(
        cmd: List[str], mirror_dir: Path, env: Dict[str, str], log_file: Path, timeout_sec: float,
    ) -> tuple[int, bool, float, str]:
        bt_flag = next(a for a in cmd if str(a).startswith("--basetemp="))
        bt_path = Path(bt_flag.split("=", 1)[1])
        s_tmp = Path(env["TEMP"])
        rep_inside = bt_path / "dast_report.json"
        rep_inside.write_text('{"passed": true}', encoding="utf-8")
        with monkeypatch.context() as mp_inner:
            mp_inner.setattr(bp.tempfile, "gettempdir", lambda: str(s_tmp))
            captured["confined_in_bt"] = bp._is_confined_report_path(rep_inside, mirror_dir)
            captured["confined_outside"] = bp._is_confined_report_path(tmp_path / "outside.json", mirror_dir)
        captured["bt_path"] = bt_path
        captured["s_tmp"] = s_tmp
        captured["env_temps"] = (env["TEMP"], env["TMP"], env["TMPDIR"])
        return 0, False, 0.01, "1 passed in 0.01s\n"

    monkeypatch.setattr(itr, "_run_single_detached_proc", _capture_proc)
    res = itr.run_detached_pytest(
        ws, targets=("tests/test_one.py",), log_dir=tmp_path / "diag", skip_mirror=True,
    )
    assert res["exit_code"] == 0
    assert captured["s_tmp"].name == "single_tmp"
    assert captured["bt_path"].parent == captured["s_tmp"]
    assert captured["env_temps"] == (str(captured["s_tmp"]), str(captured["s_tmp"]), str(captured["s_tmp"]))
    assert (captured["confined_in_bt"], captured["confined_outside"]) == (True, False)


@pytest.mark.fast
def test_g0_somega_l0_mcp_transitive_lock_files(tmp_path: Path) -> None:
    """[C4][C-079][S-OMEGA] Verifica Full-TCB _scan_scripts_disk_set, _resolve_full_tcb_targets, _is_full_hub_ctx e _verify_lock_files_map."""
    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    bare_r, skill_r, gen_r = tmp_path / "b_r", tmp_path / "s_r", tmp_path / "g_r"
    (skill_r / ".agents" / "skills").mkdir(parents=True)
    (gen_r / "nk_genome").mkdir(parents=True)
    assert (mcp_mod._is_full_hub_ctx(bare_r, bare_r / "scripts"), mcp_mod._is_full_hub_ctx(skill_r, skill_r / "scripts"), mcp_mod._is_full_hub_ctx(gen_r, gen_r / "scripts")) == (False, True, True)

    with pytest.raises(RuntimeError, match="assente da governance_lock"):
        mcp_mod._verify_lock_files_map({}, tmp_path, tmp_path, False)
    empty_sha = hashlib.sha256(b"").hexdigest()
    req_dir = tmp_path / "req_lock"
    (req_dir / "_internal" / "nk_sovereign_mcp").mkdir(parents=True)
    (req_dir / "_internal" / "nk_common").mkdir(parents=True)
    (req_dir / "__pycache__").mkdir(parents=True)
    (req_dir / "__pycache__" / "skip.pyc").write_bytes(b"p")
    for rel in (*mcp_mod._REQUIRED_LOCK_FILES, "_internal/nk_common/extra.py"):
        (req_dir / rel).write_bytes(b"")
    import stat as _st_mod

    (req_dir / ".fast_stat_cache.json").write_bytes(b"{}")
    (req_dir / "skip_me.tmp").write_bytes(b"t")
    assert mcp_mod._scan_scripts_disk_set(req_dir) == set(mcp_mod._REQUIRED_LOCK_FILES) | {"_internal/nk_common/extra.py"}
    rep_st = SimpleNamespace(st_mode=_st_mod.S_IFREG, st_file_attributes=0x400)
    ok_st = SimpleNamespace(st_mode=_st_mod.S_IFREG, st_file_attributes=0)
    rep_ent = SimpleNamespace(name="bad.py", path=str(req_dir / "bad.py"), is_symlink=lambda: False, stat=lambda follow_symlinks=False: rep_st)
    assert (mcp_mod._is_stat_reparse(rep_ent, rep_st), mcp_mod._is_stat_reparse(rep_ent, ok_st)) == (True, False)
    with pytest.raises(RuntimeError, match="Reparse point vietato in TCB scan"):
        mcp_mod._scan_tcb_dir_entry(rep_ent, "", [], set())
    assert mcp_mod._is_full_hub_ctx(bare_r, req_dir) is True
    req_map = {k: empty_sha for k in mcp_mod._REQUIRED_LOCK_FILES}
    mcp_mod._verify_lock_files_map(req_map, req_dir, req_dir.resolve(), False)
    with pytest.raises(RuntimeError, match="C4_UNTRACKED_TCB_FILE"):
        mcp_mod._verify_lock_files_map(req_map, req_dir, req_dir.resolve(), True)
    full_map = {**req_map, "_internal/nk_common/extra.py": empty_sha}
    mcp_mod._verify_lock_files_map(full_map, req_dir, req_dir.resolve(), True)
    with pytest.raises(RuntimeError, match="C4_MISSING_TCB_FILE"):
        mcp_mod._verify_lock_files_map({**full_map, "ghost.py": empty_sha}, req_dir, req_dir.resolve(), True)
    with pytest.raises(RuntimeError, match="Integrita SHA-256 fallita"):
        mcp_mod._verify_lock_files_map({**full_map, "_internal/nk_common/extra.py": "0" * 64}, req_dir, req_dir.resolve(), True)


@pytest.mark.fast
def test_g0_somega_rollback_snapshots_lifecycle_and_tamper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre save/list/restore_durable_rollback_snapshot, pruning retention e rifiuto HMAC manomesso."""
    import tempfile
    from _internal.win32_2pc_engine import lock_refreeze as rbs
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    from _internal.win32_2pc_engine.journal import BatchJournalV2

    monkeypatch.setenv("NK_ROLLBACK_SNAPSHOTS_DIR", str(tmp_path / "snaps"))
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_snap.key"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp_j"))
    repo = tmp_path / "repo_rbs"
    (repo / "scripts").mkdir(parents=True)
    target_f = repo / "scripts" / "mod_s.py"
    target_f.write_bytes(b"ORIG_V1\n")

    bid1, _jr, bd1 = BatchJournalV2.begin_batch(repo, [("scripts/mod_s.py", target_f)])
    man1 = json.loads((bd1 / "active_batch.json").read_text(encoding="utf-8"))
    snap1 = rbs.save_durable_rollback_snapshot(repo, bid1, man1, bd1 / "preimages", retention=2)
    target_f.write_bytes(b"NEW_V2\n")
    snaps = rbs.list_rollback_snapshots(repo)
    restored = rbs.restore_durable_rollback_snapshot(repo, bid1)
    assert (len(snaps), snaps[0]["batch_id"], restored["restored"], target_f.read_bytes()) == (1, bid1, True, b"ORIG_V1\n")

    for tag in ("b_ret_2", "b_ret_3"):
        rbs.save_durable_rollback_snapshot(repo, tag, man1, bd1 / "preimages", retention=2)
    kept_ids = [s["batch_id"] for s in rbs.list_rollback_snapshots(repo)]
    assert len(kept_ids) == 2 and "b_ret_3" in kept_ids

    man_p = (tmp_path / "snaps" / rbs._resolve_repo_snapshot_root(repo)[1] / "b_ret_3" / "manifest.json")
    man_p.write_text(json.dumps({**json.loads(man_p.read_text(encoding="utf-8")), "saved_at": 1.0}), encoding="utf-8")
    assert snap1.is_dir() or not snap1.exists()
    with pytest.raises(TwoPhaseCommitError, match="HMAC"):
        rbs.restore_durable_rollback_snapshot(repo, "b_ret_3")


@pytest.mark.fast
@pytest.mark.grid_g0
def test_g0_somega_lane_lease_ttl_preserve_and_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre _DEFAULT_LEASE_TTL_SEC=7200, preserve_children, refresh_owner_lanes_lease parent_cid e empty-lanes HMAC."""
    from _internal.nk_common import lane_registry as lr
    lrio = lr

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_so"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "lr_so.key"))
    now_box = [1_750_000_000.0]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])
    repo, empty_r = tmp_path / "repo_lr_so", tmp_path / "repo_lr_empty"
    repo.mkdir()
    empty_r.mkdir()

    r_keep = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", authorized_cids=["cid_child"], base_repo_seq=0)
    r_pres = lr.register_lane(repo, "l_so", "cid_own", preserve_children=True, base_repo_seq=0)
    r_drop = lr.register_lane(repo, "l_so", "cid_own", preserve_children=False, base_repo_seq=0)
    r_ttl = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", authorized_cids=["cid_child"], lease_ttl_sec=60.0, base_repo_seq=0)
    now_box[0] = r_ttl["lease_expires_at"] + 30.0
    ref_other = lr.refresh_owner_lanes_lease(repo, "cid_other")
    ref_par = lr.refresh_owner_lanes_lease(repo, "cid_par")
    ref_own = lr.refresh_owner_lanes_lease(repo, "cid_own")
    rec = lr.get_lane_record(repo, "l_so", redact_owner=False)
    assert (
        lrio._DEFAULT_LEASE_TTL_SEC, "cid_child" in r_keep["child_cids"], "cid_child" in r_pres["child_cids"], r_drop["child_cids"],
        lr.refresh_owner_lanes_lease(empty_r, "cid_par"), ref_other, ref_par, ref_own,
        rec is not None and rec["heartbeat_at"] == now_box[0] and rec["heartbeat_at"] < rec["lease_expires_at"],
        (rec or {}).get("child_cids"), lr.verify_lane_access(repo, "l_so", "cid_own"), lr.verify_lane_access(repo, "l_so", "cid_child"),
    ) == (7200.0, True, True, [], 0, 0, 1, 1, True, ["cid_child"], (True, "owner"), (True, "authorized_child"))

    reg_path_empty = lrio.resolve_lane_registry_path(empty_r)
    reg_path_empty.write_text(json.dumps({"version": 1, "lanes": {}}), encoding="utf-8")
    with pytest.raises(PermissionError, match="Integrita HMAC"):
        lrio._load_registry_unlocked(reg_path_empty)



def _run_g0_nvme_mutex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    import contextlib
    from _internal.nk_common import nvme_base_cache as nbc

    nbc_waits: list[int] = []

    @contextlib.contextmanager
    def _rec_nbc_mutex(_name: str, wait_ms: int = 0) -> Iterator[None]:
        nbc_waits.append(wait_ms)
        yield

    monkeypatch.setattr(nbc, "FailClosedNamedMutex", _rec_nbc_mutex)
    src_r, cache_r, mir_r = tmp_path / "nbc_src", tmp_path / "nbc_cache", tmp_path / "nbc_mir"
    (src_r / "scripts").mkdir(parents=True)
    (src_r / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    base_d = nbc.sync_nvme_base_cache(src_r, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda _c, _r: True, cache_root=cache_r)
    nbc.clone_nvme_base_to_mirror(base_d, mir_r, repo_root_hint=src_r)
    return nbc_waits


@pytest.mark.fast
@pytest.mark.grid_g0
def test_g0_somega_nvme_and_api_mutex_race_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-009][S-OMEGA] Copre nvme_base_cache 20s wait mutex."""
    nbc_waits = _run_g0_nvme_mutex(tmp_path, monkeypatch)
    capsys.readouterr()
    assert nbc_waits == [20000, 20000]


def _run_oracle_lock_hmac_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Any, ...]:
    from _internal.nk_common import oracle_lock as ol

    key_p = tmp_path / "keys" / "gov_ol.key"
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    ol.ensure_governance_lock_hmac_key(key_p)
    tgt_d = tmp_path / "ol_scripts"
    tgt_d.mkdir(parents=True, exist_ok=True)
    f_py = tgt_d / "mod.py"
    f_py.write_bytes(b"A = 1\r\n")
    gov_p = tmp_path / "nk_tracking" / "governance_lock.json"
    gov_p.parent.mkdir(parents=True, exist_ok=True)
    fmap = {"mod.py": ol.compute_lf_sha256(f_py)}
    wr_res = ol.write_oracle_lock_manifest(gov_p, tgt_d, fmap, sign_hmac=True, hmac_key_path=key_p)
    saved = json.loads(gov_p.read_text(encoding="utf-8"))
    ok_hmac = ol.verify_governance_lock_hmac(saved, key_p)
    ok_abs = ol.verify_governance_lock_hmac({"files": fmap})
    bad_fmt = ol.verify_governance_lock_hmac({**saved, "hmac_sha256": "not_hex"})
    tampered = ol.verify_governance_lock_hmac({**saved, "combined_sha256": "0" * 64}, key_p)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "missing.key"))
    miss_k = ol.verify_governance_lock_hmac(saved)
    f_py.write_bytes(b"A = 1\n")
    eol_ok = ol.sha256_eol_matches(f_py, fmap["mod.py"])
    return wr_res["passed"], ok_hmac, ok_abs, bad_fmt, tampered, miss_k, eol_ok


def _run_oracle_lock_mismatch_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Any, ...]:
    from _internal.nk_common import oracle_lock as ol

    tgt = tmp_path / "ol_tgt"
    tgt.mkdir(parents=True, exist_ok=True)
    (tgt / "a.py").write_text("X = 1\n", encoding="utf-8")
    empty_wr = ol.write_oracle_lock_manifest(tmp_path / "empty.json", tgt, {})
    miss_v = ol.verify_oracle_lock_manifest(tmp_path / "nope.json", tgt)
    corrupt_p = tmp_path / "corrupt.json"
    corrupt_p.write_text("{bad json", encoding="utf-8")
    corrupt_v = ol.verify_oracle_lock_manifest(corrupt_p, tgt)
    schema_p = tmp_path / "schema.json"
    schema_p.write_text(json.dumps(["bad"]), encoding="utf-8")
    schema_v = ol.verify_oracle_lock_manifest(schema_p, tgt)
    empty_p = tmp_path / "emp_lock.json"
    empty_p.write_text(json.dumps({"files": {}}), encoding="utf-8")
    empty_v = ol.verify_oracle_lock_manifest(empty_p, tgt)
    bad_ent_p = tmp_path / "bad_ent.json"
    bad_ent_p.write_text(json.dumps({"files": {"a.py": "zz", "../esc/x.py": "0" * 64, "gone.py": "1" * 64}, "combined_sha256": "bad"}), encoding="utf-8")
    bad_ent_v = ol.verify_oracle_lock_manifest(bad_ent_p, tgt)
    monkeypatch.setattr(ol, "_is_commit_train_seqlock_writing", lambda _r: False)
    reparse_dir = tmp_path / "rep_ol"
    _mk_reparse_dir(reparse_dir, tgt)
    try:
        with pytest.raises(ValueError, match="Reparse"):
            ol._assert_non_reparse_dir(reparse_dir)
    finally:
        _rm_reparse_dir(reparse_dir)
    return empty_wr["error"], miss_v["passed"], corrupt_v["passed"], schema_v["passed"], empty_v["passed"], bad_ent_v["passed"]


def _assert_facade_boot_eviction(tmp_path: Path) -> None:
    """[F-27] Verifica eviction selettiva sottomoduli prod oscurati da .staging in _evict_shadowed_submodules."""
    import types
    import _internal.nk_common as fb

    stg_d, prod_d = tmp_path / "fb_stg" / "pkg_x", tmp_path / "fb_prod" / "pkg_x"
    stg_d.mkdir(parents=True)
    prod_d.mkdir(parents=True)
    (stg_d / "a.py").write_text("X = 2\n", encoding="utf-8")
    (prod_d / "a.py").write_text("X = 1\n", encoding="utf-8")
    (prod_d / "b.py").write_text("Y = 1\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp_fb:
        mp_fb.setitem(sys.modules, "pkg_x.a", types.SimpleNamespace(__file__=str(prod_d / "a.py")))
        mp_fb.setitem(sys.modules, "pkg_x.b", types.SimpleNamespace(__file__=str(prod_d / "b.py")))
        mp_fb.setitem(sys.modules, "pkg_x.virt", types.SimpleNamespace(__file__=None))
        mp_fb.setitem(sys.modules, "pkg_x.already", types.SimpleNamespace(__file__=str(stg_d / "a.py")))
        fb._evict_shadowed_submodules("pkg_x", str(stg_d))
        res = ("pkg_x.a" not in sys.modules, "pkg_x.b" in sys.modules, "pkg_x.virt" in sys.modules, "pkg_x.already" in sys.modules, fb.__name__ in sys.modules)
    assert res == (True, True, True, True, True)


@pytest.mark.fast
@pytest.mark.grid_g0
def test_g0_somega_oracle_lock_hmac_and_error_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre oracle_lock HMAC EX-06, EOL CRLF, error branches e reparse guard."""
    h_res = _run_oracle_lock_hmac_cases(tmp_path, monkeypatch)
    m_res = _run_oracle_lock_mismatch_cases(tmp_path, monkeypatch)
    assert h_res == (True, (True, "ok"), (True, "absent"), (False, "invalid_hmac_format"), (False, "hmac_mismatch"), (False, "missing_hmac_key"), True)
    assert m_res == ("empty_files_map", False, False, False, False, False)
    _assert_facade_boot_eviction(tmp_path)


@pytest.mark.fast
def test_g0_w1a_z2_multiroot_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """Verifica iterazione multi-root di maybe_resume_queue_and_lanes_on_compact e refresh solo epoch_advanced."""
    from _internal.nk_hook_gate import pre_invocation_anchors as z2
    from _internal.nk_common import lane_registry as lr, oracle_lock as aq
    lri = lr

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_z2"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "lr_z2.key"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "q_z2" / "active_queue.json"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "q_z2.key"))
    now_box = [1_750_000_000.0]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])
    r1, r2 = tmp_path / "zr1", tmp_path / "zr2"
    r1.mkdir()
    r2.mkdir()
    lri.resolve_lane_registry_path(r1).write_text('{"version": 1, "lanes": {}}', encoding="utf-8")
    reg = lr.register_lane(r2, "lane_child", "cid_sub", parent_cid="cid_par", lease_ttl_sec=60.0, base_repo_seq=0)
    now_box[0] = reg["lease_expires_at"] + 30.0
    assert lr.get_lane_record(r2, "lane_child", redact_owner=False) is None

    aq.save_queue_state(r1, {"queue_id": "q1", "conv_id": "cid_par", "status": "PAUSED_COMPACT", "pending_lanes": ["l1"], "updated_at": 100.0})
    assert z2.maybe_resume_queue_and_lanes_on_compact([], "cid_par", "procedi", epoch_advanced=True) is False
    assert z2.maybe_resume_queue_and_lanes_on_compact([str(r1)], "default_x", "procedi", epoch_advanced=True) is False
    assert z2.maybe_resume_queue_and_lanes_on_compact([str(r2)], "cid_par", "", epoch_advanced=True) is False
    assert lr.get_lane_record(r2, "lane_child", redact_owner=False) is not None
    assert z2.maybe_resume_queue_and_lanes_on_compact([str(r1), str(r2), str(r1)], "cid_par", "procedi", epoch_advanced=True) is True
    aq.pause_queue_compact(r1)
    assert z2.maybe_resume_queue_and_lanes_on_compact([str(r1)], "cid_par", "procedi", epoch_advanced=False, is_z3_active=True) is False
    assert aq.load_queue_state(r1, "cid_par")["status"] == "PAUSED_COMPACT"
    assert z2.maybe_resume_queue_and_lanes_on_compact([str(r1)], "cid_par", "procedi", epoch_advanced=False, is_z3_active=False) is True
    assert aq.load_queue_state(r1, "cid_par")["status"] == "RUNNING"
    assert "lane_lease_refresh_failed" in capsys.readouterr().err



def _collect_top_import_roots(mod_path: Path) -> set[str]:
    roots: set[str] = set()
    for nd in ast.parse(mod_path.read_text(encoding="utf-8")).body:
        if isinstance(nd, ast.Import):
            for al in nd.names:
                roots.add(al.name.split(".")[0])
        elif isinstance(nd, ast.ImportFrom) and nd.module:
            roots.add(nd.module.split(".")[0])
    return roots


@pytest.mark.fast
def test_g0_c079_paths_helpers_proget_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-079] Copre re-export paths/paths_helpers, zero Tarjan, pure-stdlib AST e Proget/reparse helpers."""
    from _internal.nk_common import paths as p

    ph_syms = (
        "_NK_PROGET_ONLINE_CMD_RE", "_NK_PROGET_LOCALE_CMD_RE", "_EXTERNAL_PROJECTS_CMD_RE",
        "_NK_PROGET_SLICE_RE", "_UNEXPANDED_ENV_RE", "resolve_workspace_root", "_expand_env_strict",
        "_append_unique_dir_cand", "_strip_win32_device_prefix", "_normalized_path_parts_low",
        "_find_consecutive_pair", "is_nk_proget_online_path", "resolve_nk_proget_roots",
        "_has_reparse_segment", "_extract_project_child", "_resolve_legacy_external_project_root",
        "_is_online_root_match", "_resolve_proget_roots_for_path", "_is_invalid_external_raw",
    )
    ph_src = Path(p.__file__).read_text(encoding="utf-8")
    allowed_top = {"__future__", "os", "re", "sys", "tempfile", "pathlib", "typing", "_internal"}
    assert _collect_top_import_roots(Path(p.__file__)) <= allowed_top

    monkeypatch.setenv("NK_TEST_UNEXP", "%NO_SUCH_VAR_W2D%")
    with pytest.raises(ValueError, match="non espansa"):
        p._expand_env_strict("NK_TEST_UNEXP")
    monkeypatch.setenv("NK_TEST_UNEXP", str(tmp_path))
    cands: List[Path] = []
    seen: set[str] = set()
    for cand in ("", tmp_path / "x\x00y", tmp_path / "d1", tmp_path / "d1"):
        p._append_unique_dir_cand(cands, seen, cand)

    proget, ext_base = tmp_path / "NK Proget", tmp_path / "anc"
    (proget / "Locale" / "AppA").mkdir(parents=True)
    (proget / "Online" / "AppB").mkdir(parents=True)
    (ext_base / "NK_External_Projects" / "Proj1").mkdir(parents=True)
    monkeypatch.setenv("NK_PROGET_ROOT", "")
    loc_r, onl_r = p.resolve_nk_proget_roots(proget / "Locale")
    got_ph = [
        all(hasattr(p, n) for n in ph_syms),
        "from _internal.nk_common.paths import" not in ph_src,
        p._paths_attr("resolve_workspace_root", "ov"),
        p.resolve_workspace_root(str(tmp_path / "ws" / ".staging" / "a.py")) == str((tmp_path / "ws").resolve()),
        p._expand_env_strict("NK_TEST_UNEXP") == str(tmp_path), len(cands),
        loc_r == (proget / "Locale").resolve(), onl_r == (proget / "Online").resolve(),
        p.resolve_nk_proget_roots(tmp_path / "a" / "b" / "c" / "nowhere"),
        p._extract_project_child((proget / "Locale" / "AppA").resolve(), loc_r) == (proget / "Locale" / "AppA").resolve(),
        p._extract_project_child((proget / "Locale" / ".staging").resolve(), loc_r),
        p._is_online_root_match((proget / "Online" / "AppB").resolve(), onl_r), p._is_online_root_match(tmp_path, None),
        p._resolve_legacy_external_project_root((ext_base / "NK_External_Projects" / "Proj1").resolve(), ext_base) == (ext_base / "NK_External_Projects" / "Proj1").resolve(),
        p._resolve_legacy_external_project_root((ext_base / "NK_External_Projects" / ".staging").resolve(), None),
        p.is_nk_proget_online_path(tmp_path / "NK Proget" / "Online" / "app" / "x.py"),
        p.is_nk_proget_online_path("NK Proget/Online/app.py"),
        p.is_nk_proget_online_path(tmp_path / "scripts" / "x.py"),
        p._has_reparse_segment(""),
    ]
    assert got_ph == [True, True, "ov", True, True, 2, True, True, (None, None), True, None, True, False, True, None, True, True, False, True]
    monkeypatch.setattr(p, "_has_reparse_segment", lambda _raw: True)
    assert p.resolve_external_project_root(str(proget / "Locale" / "AppA" / "f.py")) is None


@pytest.mark.fast
def test_g0_w2db_win32_proc_helpers_ports_matching_and_scan(tmp_path: Path) -> None:
    """[C-001][C-002] Verifica re-export su win32_proc, porte, CIM JSON parser, Online RO, psutil e scan."""
    from _internal import safe_cleanup_dev_servers as wp
    wph = wp

    cim_single = wph._parse_cim_json_rows(json.dumps({"ProcessId": 12, "Name": "Py.EXE", "CommandLine": "A", "ExecutablePath": "B"}))
    cim_list = wph._parse_cim_json_rows(json.dumps([{"ProcessId": True}, "skip", {"ProcessId": 99, "Name": "Node", "CommandLine": None, "ExecutablePath": None}]))
    ws = tmp_path / "ws_ext"
    (ws / "NK_External_Projects").mkdir(parents=True)

    got_wp1 = [
        wp.parse_ports_arg is wph.parse_ports_arg, wp._parse_cim_json_rows is wph._parse_cim_json_rows,
        wp._read_linux_proc_info is wph._read_linux_proc_info, wph.parse_ports_arg(None),
        wph.parse_ports_arg("8000, bad, 70000, 8000, 3000"), wph.parse_ports_arg([5000, 0, 5000]), wph.parse_ports_arg([]),
        wph._is_subpath_str("c:\\ws\\a", "c:\\ws\\"), wph._is_subpath_str("", "c:\\ws"),
        wph._cmd_mentions_norm_root('py "c:\\ws\\a.py"', "c:\\ws"), wph._cmd_mentions_norm_root("", "c:\\ws"),
        cim_single, cim_list, any("nk_external_projects" in p for p in wph._iter_external_workspace_norms(ws)),
    ]
    assert got_wp1 == [True, True, True, wph.TARGET_PORTS, [8000, 3000], [5000], wph.TARGET_PORTS, True, False, True, False, {12: ("py.exe", "a", "b")}, {99: ("node", "", "")}, True]
    got_wp2 = [
        wph._process_targets_readonly_online("c:\\nk proget\\online\\x", "", ""),
        wph._matches_any_norm_root("c:\\ws\\x", "", "", ["c:\\ws"]),
        wph._matches_any_norm_root("c:\\nk proget\\online\\x", "", "", ["c:\\nk proget"]),
        wph._safe_psutil_proc_exe(SimpleNamespace(exe=lambda: "py.exe")),
        wph._safe_psutil_proc_exe(SimpleNamespace(exe=lambda: (_ for _ in ()).throw(PermissionError("no")))),
        wph._read_linux_proc_info(999999999),
        wph._call_target_fn(lambda pid, _ws: pid == 5, 5, ws, True),
        wph._call_target_fn(lambda pid, _ws, strict_scope=False: strict_scope and pid == 5, 5, ws, True),
        wph._parse_scan_line_pairs("  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 42"),
        wph._parse_scan_line_pairs('LISTEN 0 128 [::1]:8080 [::]:* users:(("py",pid=9,fd=3))'),
    ]
    assert got_wp2 == [True, True, False, "py.exe", "", None, True, True, [(8000, 42)], [(8080, 9)]]


@pytest.mark.fast
def test_g0_w2db_win32_proc_cim_queries_and_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-001][C-002] Verifica _query_win32_cim_processes, edge cases e is_target_workspace_process."""
    from _internal import safe_cleanup_dev_servers as wp

    assert wp._query_win32_cim_processes([]) == {}
    sys_lin = SimpleNamespace(platform="linux")
    monkeypatch.setattr(wp, "_facade_attr", lambda k, d: {"sys": sys_lin}.get(k, d))
    assert wp._query_win32_cim_processes([123]) == {}

    ok_sub = SimpleNamespace(run=lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=json.dumps({"ProcessId": 999, "Name": "python.exe", "CommandLine": "app.py", "ExecutablePath": "py.exe"})))
    monkeypatch.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": ok_sub}.get(k, d))
    assert wp._query_win32_cim_processes([999, -1]) == {999: ("python.exe", "app.py", "py.exe")}

    bad_sub = SimpleNamespace(run=lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="err"))
    monkeypatch.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": bad_sub}.get(k, d))
    assert wp._query_win32_cim_processes([999]) == {}

    sub_called: List[int] = []
    blank_sub = SimpleNamespace(run=lambda *_a, **_k: sub_called.append(1) or SimpleNamespace(returncode=0, stdout="   "))
    monkeypatch.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": blank_sub}.get(k, d))
    assert wp._query_win32_cim_processes([0, -2]) == {} and sub_called == []
    assert wp._query_win32_cim_processes([10, 10, -2]) == {} and sub_called == [1]

    err_sub = SimpleNamespace(run=lambda *_a, **_k: (_ for _ in ()).throw(TimeoutError("t")))
    monkeypatch.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": err_sub}.get(k, d))
    assert wp._query_win32_cim_processes([11]) == {}
    monkeypatch.undo()
    assert (wp.is_target_workspace_process(0, tmp_path), wp.is_target_workspace_process(os.getpid(), tmp_path), wp.is_target_workspace_process(os.getppid(), tmp_path)) == (False, False, False)


@pytest.mark.fast
def test_g0_c079_platform_runner_facade_commands_and_argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-079] Verifica _internal.platform_runner, facade_helpers, argv/env, Grid TIA e CLI parser."""
    import platform_runner as pr
    from _internal import platform_runner as pr_pkg
    import _internal.platform_runner as fh

    bat = tmp_path / "run.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    env_r = fh._build_subprocess_env({"X": "1"}, True)
    ns = fh._build_cli_parser().parse_args(["--pytest-isolated", "--with-coverage", "--lane-id", "w2d_b", "--json"])
    monkeypatch.setitem(sys.modules, "platform_runner", SimpleNamespace(_PROBE_VAL=77))
    got_pr1 = [
        pr._normalize_python_command is fh._normalize_python_command, pr._tokenize_command_no_shell is fh._tokenize_command_no_shell,
        pr._prepare_argv_no_shell is fh._prepare_argv_no_shell, pr._build_cli_parser is fh._build_cli_parser,
        pr_pkg._facade_attr("_MISSING_ATTR", "fallback"), pr_pkg._facade_attr("_PROBE_VAL", 0),
        pr._resolve_prod_scripts_dir(tmp_path / ".staging" / "scripts"),
        pr._resolve_prod_scripts_dir(tmp_path / ".staging" / "lanes" / "w2d_b" / "scripts"),
        pr._resolve_prod_scripts_dir(tmp_path / "scripts"),
        fh._normalize_python_command(["python", "a.py"]), fh._normalize_python_command(["python"]),
        fh._normalize_python_command(["python", "-B", "-u", "a.py"]), fh._normalize_python_command(["python", "-B", "-X", "-u", "a.py"])[:2],
        fh._tokenize_command_no_shell(" a  b "), fh._normalize_python_command(["pytest", "-q"])[-2:],
        "-u -m pytest" in str(fh._normalize_python_command("pytest -q")), " -u " in str(fh._normalize_python_command("python3 app.py")),
        fh._normalize_python_command(99), fh._tokenize_command_no_shell('py "a \\"b\\"" \'c d\''),
    ]
    assert got_pr1 == [True, True, True, True, "fallback", 77, tmp_path / "scripts", tmp_path / "scripts", tmp_path / "scripts", ["python", "-u", "a.py"], ["python", "-u"], ["python", "-B", "-u", "a.py"], ["python", "-u"], ["a", "b"], ["pytest", "-q"], True, True, 99, ["py", 'a "b"', "c d"]]
    got_pr2 = [
        fh._prepare_argv_no_shell([str(bat), "ok"], {}), fh._decode_stream_output("ok"), fh._decode_stream_output(b"by"), fh._decode_stream_output(None),
        env_r["X"], env_r["PYTHONUTF8"], fh._build_shell_command_target("echo hi"), isinstance(fh._build_shell_command_target(["echo", "hi"]), str),
        (ns.pytest_isolated, ns.coverage, ns.lane_id, ns.json),
        fh._resolve_grid_isolated_targets(SimpleNamespace(full_grid=False, grid_tier=None, targets=["tests/a.py"]), tmp_path, ()),
    ]
    assert got_pr2 == [[str(bat), "ok"], "ok", "by", "", "1", "1", "echo hi", True, (True, True, "w2d_b", True), (("tests/a.py",), None)]

    for bad in ("a\x00b", "a & b", "echo $(id)", '"unclosed'):
        with pytest.raises(ValueError):
            fh._tokenize_command_no_shell(bad)
    for fn, pat in (
        (lambda: fh._prepare_argv_no_shell([str(bat), "a&b"], {}), ".bat/.cmd"),
        (lambda: fh._prepare_argv_no_shell([sys.executable, "x\x00y"], {}), "Null byte"),
        (lambda: fh._build_shell_command_target("echo\nhi"), "shell"),
        (lambda: fh._resolve_grid_isolated_targets(SimpleNamespace(full_grid=True, grid_tier=None), tmp_path, ("-k", "x")), "-k/--deselect"),
    ):
        with pytest.raises(ValueError, match=pat):
            fn()


def _verify_pr_cache_eviction_and_getattr(pr: Any, pkg_int: Any, stg_internal: str, tmp_path: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    fake_stg_nkc, fake_prod_nkc, fake_pref_nkc = tmp_path / "r/_evict_stg/nk_common", tmp_path / "r/_evict_prod/nk_common", tmp_path / "r/_evict_stg/nk_common_other"
    fake_stg_nkc.mkdir(parents=True, exist_ok=True); fake_prod_nkc.mkdir(parents=True, exist_ok=True); fake_pref_nkc.mkdir(parents=True, exist_ok=True)
    (fake_stg_nkc / "__init__.py").write_text("# stg nkc\n", encoding="utf-8")
    pkg_int.__path__ = ["X_TAIL", stg_internal]
    pr._prepend_pkg_overlay(pkg_int, stg_internal)
    assert pkg_int.__path__ == [stg_internal, "X_TAIL"]
    saved_nkc = {k: v for k, v in sys.modules.items() if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")}
    try:
        sys.modules["_internal.nk_common.sub"] = sys.modules["_internal.other"] = type("M", (), {})()
        sys.modules["_internal.nk_common"] = type("M", (), {"__file__": str(fake_prod_nkc / "__init__.py")})()
        pr._evict_prod_nkc_cache(str(tmp_path / "r/no_init_nkc"))
        c1 = "_internal.nk_common" in sys.modules
        sys.modules["_internal.nk_common"] = type("M", (), {"__file__": str(fake_stg_nkc / "__init__.py")})()
        pr._evict_prod_nkc_cache(str(fake_stg_nkc))
        c2 = ("_internal.nk_common" in sys.modules, "_internal.nk_common.sub" in sys.modules)
        sys.modules["_internal.nk_common"] = type("M", (), {"__file__": str(fake_pref_nkc / "__init__.py")})()
        pr._evict_prod_nkc_cache(str(fake_stg_nkc))
        c3 = ("_internal.nk_common" in sys.modules, "_internal.nk_common.sub" in sys.modules, "_internal.other" in sys.modules)
    finally:
        for k in [k for k in sys.modules if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")]:
            sys.modules.pop(k, None)
        sys.modules.update(saved_nkc)
        sys.modules.pop("_internal.other", None)
    assert (c1, c2, c3) == (True, (True, True), (False, False, True))


def _verify_pr_getattr_exports(pr: Any) -> None:
    from _internal.nk_common import grid_tia as _gt_mod
    assert (pr.load_manifest is _gt_mod.load_grid_manifest, pr.map_script_to_grid is _gt_mod.map_script_to_grid) == (True, True)
    with pytest.raises(AttributeError):
        _ = pr.nonexistent_attr_g0_c079


@pytest.mark.fast
def test_g0_c079_platform_runner_ensure_paths_and_main_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-079] Verifica _ensure_nk_common_paths su staging e stream stdout/stderr trailing newline in main."""
    import platform_runner as pr
    import _internal as pkg_int
    import _internal.nk_common as pkg_nkc
    facade_boot = pkg_nkc

    stg_scripts = tmp_path / "r" / ".staging" / "scripts"
    (stg_scripts / "_internal" / "nk_common").mkdir(parents=True)
    (tmp_path / "r" / "scripts").mkdir(parents=True)
    fake_pr = stg_scripts / "platform_runner.py"
    fake_pr.write_text("# stg\n", encoding="utf-8")

    saved_sys_path = list(sys.path)
    saved_int = list(pkg_int.__path__)
    saved_nkc = list(pkg_nkc.__path__)
    boot_calls: List[str] = []
    try:
        fake_init = lambda f, pkg=None: boot_calls.append(str(f)) or str(stg_scripts)
        monkeypatch.setattr(facade_boot, "init_nk_facade", fake_init)
        monkeypatch.setattr(pr, "__file__", str(fake_pr))
        monkeypatch.setattr(pr, "_resolve_prod_scripts_dir", lambda _p: tmp_path / "r" / "scripts")
        pr._ensure_nk_common_paths()
        pr._ensure_nk_common_paths()
        assert (sys.path.count(str(stg_scripts)), str(stg_scripts) in sys.path, str(stg_scripts / "_internal") in list(pkg_int.__path__), boot_calls) == (1, True, True, [str(fake_pr), str(fake_pr)])

        stg_no_nkc = tmp_path / "r2" / ".staging" / "scripts"
        stg_no_nkc.mkdir(parents=True)
        (tmp_path / "r2" / "scripts").mkdir(parents=True)
        fake_pr2 = stg_no_nkc / "platform_runner.py"
        fake_pr2.write_text("# stg2\n", encoding="utf-8")
        monkeypatch.setattr(pr, "__file__", str(fake_pr2))
        monkeypatch.setattr(pr, "_resolve_prod_scripts_dir", lambda _p: tmp_path / "r2" / "scripts")
        pr._ensure_nk_common_paths()
        assert str(stg_no_nkc / "_internal") not in list(pkg_int.__path__)
        _verify_pr_cache_eviction_and_getattr(pr, pkg_int, str(stg_scripts / "_internal"), tmp_path, monkeypatch)
    finally:
        sys.path[:] = saved_sys_path
        pkg_int.__path__ = saved_int
        pkg_nkc.__path__ = saved_nkc

    _verify_pr_getattr_exports(pr)
    monkeypatch.setattr(pr, "safe_subprocess_run", lambda **_kw: (0, "no_nl_out", "no_nl_err"))
    monkeypatch.setattr(sys, "argv", ["platform_runner.py", "--cmd", "echo ok"])
    assert pr.main() == 0
    captured = capsys.readouterr()
    assert captured.out.endswith("\n") and captured.err.endswith("\n")


def test_g0_w3_lane_registry_edge_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre rami errore, TTL/lease refresh, claim_token e release_lane in lane_registry."""
    from _internal.nk_common import lane_registry as lr

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_lr_w3"))
    ws = tmp_path / "ws_lr_w3"
    (ws / ".staging").mkdir(parents=True)
    tp = tmp_path / "tp.jsonl"
    tp.write_text('{"source":"USER","content":"sender=c_own"}\n', encoding="utf-8")
    miss_reg = lr.verify_lane_access(ws, "l_miss", "c_own")
    miss_rel = lr.release_lane(ws, "l_miss", "c_own")
    miss_ref = lr.refresh_owner_lanes_lease(ws, "c_own")
    rec = lr.register_lane(ws, "l_w3", "c_own", base_repo_seq=0, lease_ttl_sec=60.0)
    lr.authorize_lane_child(ws, "l_w3", "c_own", "c_child")
    lr.refresh_lane_claim(ws, "l_w3", "c_own", claim_token=rec["claim_secret"])
    ref_cnt = lr.refresh_owner_lanes_lease(ws, "c_own", lease_ttl_sec=120.0)
    errs: list[str] = []
    for fn in (
        lambda: lr.register_lane(ws, "l_x", "default_bad"),
        lambda: lr.claim_lane(ws, "l_w3", "default_bad", "sec"),
        lambda: lr.claim_lane(ws, "l_w3", "c_sub", "   "),
        lambda: lr.authorize_lane_child(ws, "l_w3", "c_other", "c_sub"),
        lambda: lr.refresh_lane_claim(ws, "l_w3", "c_other"),
        lambda: lr.refresh_lane_claim(ws, "l_w3", "c_own", claim_token="wrong"),
        lambda: lr.release_lane(ws, "l_w3", "c_other"),
    ):
        try:
            fn()
            errs.append("OK")
        except (ValueError, PermissionError) as exc:
            errs.append(type(exc).__name__)
    got = [
        miss_reg, miss_rel, miss_ref, ref_cnt,
        lr.verify_lane_access(ws, "../bad", "c_own"),
        lr.verify_lane_access(ws, "l_w3", "c_other", transcript_path=tp),
        lr.get_lane_record(ws, "l_w3", redact_owner=True)["owner_cid"],  # type: ignore[index]
        lr.release_lane(ws, "l_w3", None, force=True),
        lr.get_lane_record(ws, "l_w3"), errs,
    ]
    assert got == [
        (False, "lane_not_registered"), False, 0, 1, (False, "invalid_lane_id"),
        (False, "foreign_cid_denied"), "<redacted>", True, None,
        ["ValueError", "ValueError", "ValueError", "PermissionError", "PermissionError", "PermissionError", "PermissionError"],
    ]


def test_g0_w3_ledger_lock_io_edge_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre _active_kernel32, LedgerMutexLock e recovery lock corrotto/stantio in ledger_lock_io."""
    from _internal.nk_common import ledger_runtime as lli

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_lli"))
    lk_path = tmp_path / "test_lli.lock"
    with lli.LedgerMutexLock(lk_path, wait_ms=2000):
        pass
    monkeypatch.setitem(sys.modules, "schemas.dual_ledgers", SimpleNamespace(_kernel32="fake_k32_mod"))
    overridden = lli._active_kernel32()
    monkeypatch.delitem(sys.modules, "schemas.dual_ledgers", raising=False)
    monkeypatch.setattr(lli, "_active_kernel32", lambda: SimpleNamespace(OpenProcess=lambda *_a: 0, GetLastError=lambda: lli.ERROR_ACCESS_DENIED))
    acc_alive = lli.PIDFileLock._is_pid_alive(99999)
    monkeypatch.undo()
    lk_path.write_text("{corrupt", encoding="utf-8")
    os.utime(lk_path, (time.time() - 10.0, time.time() - 10.0))
    pfl = lli.PIDFileLock(lk_path, stale_timeout_sec=1.0, acquire_timeout_sec=2.0)
    with pfl:
        acq_state = pfl.acquired
    pfl_busy = lli.PIDFileLock(lk_path, stale_timeout_sec=30.0, acquire_timeout_sec=0.02)
    lk_path.write_text(json.dumps({"pid": os.getpid(), "nonce": "n", "timestamp": time.time()}), encoding="utf-8")
    busy_ok = pfl_busy.acquire(timeout_sec=0.02)
    lk_path.write_text(json.dumps({"pid": 99999999, "nonce": "dead", "timestamp": 1.0}), encoding="utf-8")
    pfl_dead = lli.PIDFileLock(lk_path, stale_timeout_sec=1.0, acquire_timeout_sec=2.0)
    dead_ok = pfl_dead.acquire()
    pfl_dead.release()
    assert [overridden, acc_alive, lli.PIDFileLock._is_pid_alive(0), acq_state, pfl.acquired, busy_ok, dead_ok] == [
        "fake_k32_mod", True, False, True, False, False, True,
    ]


def test_g0_w3_nvme_mirror_and_transcript_guards_branches(tmp_path: Path) -> None:
    """[W3] Copre mirror helper, tombstone sync tests e transcript_guards in nk_common."""
    from _internal.nk_common import nvme_base_cache as nmh, transcript_guards as tg

    ws = tmp_path / "ws_nmh"
    mir = tmp_path / "mir_nmh"
    for d in (ws / "tests", ws / ".staging" / "tests", ws / "01_Blue", mir / "tests", tmp_path / "NK_External_Projects", tmp_path / "NK Proget" / "Locale"):
        d.mkdir(parents=True, exist_ok=True)
    (mir / "tests" / "test_old.py").write_text("OLD = 1\n", encoding="utf-8")
    (mir / ".staging" / "tests").mkdir(parents=True, exist_ok=True)
    (mir / ".staging" / "tests" / "test_new.py").write_text("NEW = 1\n", encoding="utf-8")
    (mir / ".staging" / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["tests/test_old.py"]}), encoding="utf-8")
    nmh._sync_staging_tests_for_pytest(mir, ws)
    junc = tmp_path / "junc_nmh"
    _mk_reparse_dir(junc, tmp_path / "junc_tgt")
    unlinked = nmh._unlink_reparse_only(junc)
    bad_del = tmp_path / "bad_del_dir"
    bad_del.mkdir()
    (bad_del / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    tp_missing = tmp_path / "no_tp.jsonl"
    got = [
        (mir / "tests" / "test_old.py").exists(), (mir / "tests" / "test_new.py").exists(),
        unlinked, nmh._load_deleted_set(bad_del), nmh._is_safe_local_dir(ws / "missing", ws),
        "01_Blue" in nmh._iter_mirror_subdir_names(ws),
        nmh._is_sibling_projects_parent(tmp_path / "NK_External_Projects"),
        nmh._is_sibling_projects_parent(tmp_path / "NK Proget" / "Locale"),
        nmh._is_mirror_root_file(Path(".env")), nmh._is_mirror_root_file(Path("pyproject.toml")),
        nmh._resolve_mirror_targets(mir, ws, [f"{ws.as_posix()}/.staging/lanes/l1/tests/a.py", ".staging/lanes/l1/scripts/a.py"]),
        (tg.valid_token_int(True), tg.valid_token_int(-1), tg.valid_token_int(5)),
        tg.extract_actual_tokens_from_record({"usage": {"input_tokens": 0, "cache_read_tokens": 0}, "metadata": {"total_tokens": 42}}),
        (tg.estimate_tokens(""), tg.is_subagent_head_bytes(b""), tg.is_subagent_transcript_head(tp_missing)),
        tg.is_subagent_head_bytes(b'{"source":"MODEL","content":"<subagent_reminder>"}\n'),
        tg.is_subagent_head_bytes(b"<subagent_reminder>\n"),
        tg._extract_record_content_str({"content": [{"text": "a"}, {"content": "b"}]}),
    ]
    assert got == [
        False, True, True, set(), False, True, True, True, False, True,
        ["tests/a.py", ".staging/scripts/a.py"], (None, None, 5), 42,
        (0, False, False), False, True, "a\nb",
    ]


def _assert_agv_sig_and_main_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """Copre exclude_lanes in _attach_sast_signature e scan_root/CLI fail-closed in ast_guard_validator.main."""
    import sys
    import ast_guard_validator as agv
    from _internal.nk_common import command_ledger as rs, io as sm

    excl: List[bool] = []
    seen_roots: List[Path] = []
    sub_ws = tmp_path / "cwd_app"
    (sub_ws / "scripts").mkdir(parents=True)
    empty_cwd = tmp_path / "empty_cwd"
    empty_cwd.mkdir()
    with monkeypatch.context() as mp:
        fake_sha = lambda _d, exclude_lanes=False: (excl.append(exclude_lanes), "0" * 64)[1]
        fake_sign = lambda *_a, **_k: {"report_signature": {"hmac_sha256": "f" * 64}}
        mp.setattr(sm, "compute_staging_manifest_sha256", fake_sha)
        mp.setattr(rs, "sign_report_payload", fake_sign)
        agv._attach_sast_signature({}, tmp_path, None, (tmp_path, tmp_path / ".staging", set()))
        agv._attach_sast_signature({}, tmp_path, None, (tmp_path, tmp_path / ".staging" / "lanes" / "w0", set()))
        mp.setattr(sys, "argv", ["ast_guard_validator.py", "--target", "all", "--json"])
        mp.setattr(agv, "collect_cli_raw_targets_with_lane", lambda _a, sr, _l: (_ for _ in ()).throw(ValueError("bad_tgt")) if (seen_roots.append(sr) or True) else None)
        mp.chdir(sub_ws)
        rc_sub = agv.main()
        capsys.readouterr()
        mp.chdir(empty_cwd)
        rc_empty = agv.main()
        capsys.readouterr()
    assert (excl, rc_sub, rc_empty, seen_roots) == ([True, False], 2, 2, [sub_ws.resolve(), Path(agv.resolve_facade_workspace_root(agv.__file__)).resolve()])


def test_g0_w2c2_agv_io_error_and_validator_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """Copre IO_ERROR main ast_guard_validator.py e _is_public_or_protected/_resolve_production_counterpart validator.py."""
    import ast_guard_validator as agv
    from _internal import ast_guard_validator as agv_mod
    from _internal.ast_guard_validator import validator as agv_val

    ws = tmp_path / "agv_io_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    prod_f = ws / "scripts" / "real.py"
    prod_f.write_text("X = 1\n", encoding="utf-8")
    stg_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "real.py"
    stg_f.write_text("X = 2\n", encoding="utf-8")
    miss_stg = ws / ".staging" / "lanes" / "l1" / "scripts" / "only_stg.py"
    miss_stg.write_text("X = 3\n", encoding="utf-8")
    bad_f = ws / "scripts" / "bad_utf8.py"
    bad_f.write_bytes(b"\xff\xfe\x00\x80")

    monkeypatch.setattr(sys, "argv", ["ast_guard_validator.py", "--target", str(bad_f), "--json"])
    monkeypatch.chdir(ws)
    rc_io = agv.main()
    payload = json.loads(capsys.readouterr().out)
    anchor = next(iter(agv_val.PROTECTED_SECURITY_ANCHORS))
    assert (rc_io != 0, payload["total_violations"], payload["sast_critical"], payload["violations"][0]["rule"]) == (True, 1, 1, "IO_ERROR")
    pub_got = (
        agv_val._is_public_or_protected("pub_fn", "m.pub_fn"),
        agv_val._is_public_or_protected("__init__", "C.__init__"),
        agv_val._is_public_or_protected("__only_left", "C.__only_left"),
        agv_val._is_public_or_protected("_only_right__", "C._only_right__"),
        agv_val._is_public_or_protected("_priv", "m._priv"),
        agv_val._is_public_or_protected(anchor, f"m.{anchor}"),
        agv_val._is_public_or_protected("_other", anchor),
        agv_val._resolve_production_counterpart(stg_f, ws) == prod_f.resolve(),
        agv_val._resolve_production_counterpart(miss_stg, ws) is None,
        agv_val._resolve_production_counterpart(prod_f, ws) is None,
    )
    pos_viols: List[Any] = []
    agv_val._check_sig_pos_args(
        "f_req",
        agv_mod.FunctionSignatureSnapshot(name="f_req", is_async=False, pos_args=["a", "b"], defaults_count=1),
        agv_mod.FunctionSignatureSnapshot(name="f_req", is_async=False, pos_args=["a", "b", "c"], defaults_count=1),
        pos_viols,
    )
    assert len(pos_viols) == 1
    assert pub_got == (True, True, False, False, False, True, True, True, True, True)


def test_g0_w3_autonomous_queue_and_cleanup_cli_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W3] Copre validazioni autonomous_queue e branch cleanup_cli senza sottoprocessi reali."""
    from _internal.nk_common import oracle_lock as aq, session_grant_store as sgs
    import _internal.safe_cleanup_dev_servers as cc

    qp = tmp_path / "q.json"
    qp.write_text('{"repo_hash12":"bad"}', encoding="utf-8")
    calls: List[Dict[str, Any]] = []
    monkeypatch.setattr(cc, "_scan_netstat_listening_pids", lambda **kw: (calls.append(kw), {5050})[1])
    monkeypatch.setattr(cc, "get_active_leased_pids_and_ports", lambda _ws, exclude_lane_id=None: (set(), set()))
    monkeypatch.setattr(cc, "psutil", SimpleNamespace(Process=lambda _p: (_ for _ in ()).throw(RuntimeError("ps_err"))), raising=False)
    monkeypatch.setattr(cc, "_HAS_PSUTIL", True)
    monkeypatch.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {5050})
    monkeypatch.setattr(cc, "kill_pid_tree", lambda _p: True)
    rc_txt = cc.run_cleanup(tmp_path, dry_run=True, as_json=False, ports="8080", lane_id="w3", strict_scope=True)
    rc_lst = cc.main(["--workspace-root", str(tmp_path), "--lease-op", "list", "--lane-id", "w3", "--json"])
    capsys.readouterr()
    got = [
        pytest.raises(ValueError, aq._check_int, True, 0, 5, "x").typename,
        pytest.raises(ValueError, aq._check_ts, float("inf")).typename,
        pytest.raises(ValueError, aq._norm_lanes, 123, "p").typename,
        pytest.raises(ValueError, aq._validate_queue_promo_bounds, {"used_promotions": 5, "max_promotions": 2}).typename,
        pytest.raises(ValueError, aq._normalize_queue_state, {"schema_version": "v2"}).typename,
        pytest.raises(ValueError, aq._read_env_unlocked, qp, "ok12", None).typename,
        sgs.maybe_issue_host_session_grant(None, "cid", "0" * 64),
        cc._call_netstat_scan(resolved_ws=tmp_path, strict_scope=True, port_range=(1, 2), port_set={3}, lane_id="w3"),
        cc._scan_ports_compat(workspace_root=tmp_path, strict_scope=False, port_set={80}),
        cc._invoke_get_pids(lambda _ps, workspace_root=None: {99}, [80], tmp_path, True, "w3"),
        rc_txt, rc_lst, sorted(calls[0].keys()),
    ]
    assert got == [
        "ValueError", "ValueError", "ValueError", "ValueError", "ValueError", "ValueError",
        None, {5050}, {5050}, {99}, 0, 0,
        ["exclude_lane_id", "port_range", "port_set", "strict_scope", "workspace_root"],
    ]
    _assert_agv_sig_and_main_branches(tmp_path, monkeypatch, capsys)


@pytest.mark.fast
def test_nvme_base_cache_prune_scandir_and_reparse_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifica pruning iterativo os.scandir in nvme_base_cache con skip reparse point."""
    import stat as _stat
    from _internal.nk_common import nvme_base_cache as nbc

    base = tmp_path / "nvme_base"
    kept_f = base / "kept_dir" / "keep.py"
    stale_ro = base / "stale_dir" / "nested" / "old.py"
    rep_f = base / "rep_link" / "inside.py"
    for fp in (kept_f, stale_ro, rep_f):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("x = 1\n", encoding="utf-8")
    os.chmod(stale_ro, _stat.S_IREAD)
    try:
        monkeypatch.setattr(nbc, "is_reparse_entry", lambda e: e.name == "rep_link")
        nbc._prune_stale_base_files(base, {"kept_dir/keep.py": (kept_f, 1, 6)})
        assert (base.is_dir(), kept_f.is_file(), stale_ro.exists(), (base / "stale_dir").exists(), rep_f.is_file()) == (True, True, False, False, True)
    finally:
        if stale_ro.exists():
            os.chmod(stale_ro, _stat.S_IWRITE | _stat.S_IREAD)


@pytest.mark.fast
def test_g0_w1_boot_facade_and_copy_tree_overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W1] Copre _boot.resolve_prod_scripts_dir, boot_facade e _copy_tree_overlay."""
    import _internal.nk_common as fb
    from _internal.nk_common import nvme_base_cache as nmh

    boot_mod = load_nk_script_module("_boot")
    hub = tmp_path / "hub"
    p_prod = hub / "scripts" / "f.py"
    p_stg = hub / ".staging" / "scripts" / "f.py"
    p_lane = hub / ".staging" / "lanes" / "w1" / "scripts" / "f.py"
    p_other = hub / "other" / "lanes" / "w1" / "scripts" / "f.py"
    for fp in (p_prod, p_stg, p_lane, p_other):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("", encoding="utf-8")

    exp_prod = str(p_prod.parent.resolve())
    assert boot_mod.resolve_prod_scripts_dir(str(p_stg)) == (str(p_stg.parent.resolve()), exp_prod, True)
    assert boot_mod.resolve_prod_scripts_dir(str(p_lane)) == (str(p_lane.parent.resolve()), exp_prod, True)
    assert boot_mod.resolve_prod_scripts_dir(str(p_prod))[2] is False
    assert boot_mod.resolve_prod_scripts_dir(str(p_other))[2] is False

    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != exp_prod])
    monkeypatch.setattr(fb, "init_nk_facade", lambda *_a, **_k: "ok")
    assert boot_mod.boot_facade(str(p_prod), pkg="nk_common") == "ok"
    assert exp_prod in sys.path

    ov_src, ov_dst = tmp_path / "ov_src", tmp_path / "ov_dst"
    for rp in ("sub/ok.py", "ign_dir/no.py", ".gitkeep", ".deleted_files.json", "ign.txt"):
        fp = ov_src / rp
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("x", encoding="utf-8")
    nmh._copy_tree_overlay(ov_src, ov_dst, lambda _r, _n: {"ign_dir", "ign.txt"})
    assert (ov_dst / "sub" / "ok.py").is_file()
    assert not (ov_dst / "ign_dir").exists()
    assert not (ov_dst / ".gitkeep").exists()
    assert not (ov_dst / ".deleted_files.json").exists()
    assert not (ov_dst / "ign.txt").exists()


@pytest.mark.fast
def test_g0_w1_expand_heavy_target_boundary(tmp_path: Path) -> None:
    """[W1] Copre soglia weight_ms=2500 e <= target_ms in _expand_heavy_target."""
    from _internal.nk_common import pytest_parallel as pst

    tf = tmp_path / "tests" / "t_heavy.py"
    tf.parent.mkdir(parents=True)
    tf.write_text("".join(f"def test_f{i}(): pass\n" for i in range(6)), encoding="utf-8")
    assert len(pst._expand_heavy_target("tests/t_heavy.py", 2500, tmp_path, 2499)) >= 2
    assert pst._expand_heavy_target("tests/t_heavy.py", 2499, tmp_path, 1000) == [(2499, ["tests/t_heavy.py"])]
    assert pst._expand_heavy_target("tests/t_heavy.py", 3000, tmp_path, 3000) == [(3000, ["tests/t_heavy.py"])]


@pytest.mark.fast
def test_g0_w2c1_cleanup_and_runner_edge_killers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2C1] Uccide mutanti su _tokenize_command_no_shell e _should_collect_psutil_conn."""
    from types import SimpleNamespace
    from _internal.platform_runner import _tokenize_command_no_shell
    from _internal.safe_cleanup_dev_servers import _should_collect_psutil_conn

    _ = tmp_path, monkeypatch
    assert _tokenize_command_no_shell('prog "a b" "c \\"d\\"" \'e\\"\' ""') == ["prog", "a b", 'c "d"', 'e\\"', ""]
    for bad_cmd in ('prog "open', "echo a | b", "echo\x00x", "echo $(id)"):
        with pytest.raises(ValueError):
            _tokenize_command_no_shell(bad_cmd)

    ps = SimpleNamespace(CONN_LISTEN="LISTEN")
    mk = lambda st, port, pid: SimpleNamespace(status=st, laddr=SimpleNamespace(port=port) if port else None, pid=pid)
    assert _should_collect_psutil_conn(mk("LISTEN", 3000, 10), ps, 99, {20}, {4000}, None, {3000}) == 10
    assert _should_collect_psutil_conn(mk("LISTEN", 3000, 11), ps, 99, set(), set(), (3000, 3005), None) == 11
    assert _should_collect_psutil_conn(mk("LISTEN", 3005, 12), ps, 99, set(), set(), (3000, 3005), None) == 12
    assert all(
        _should_collect_psutil_conn(conn, ps, 99, {20}, {4000}, pr, pset) is None
        for conn, pr, pset in (
            (mk("ESTABLISHED", 3000, 10), None, {3000}),
            (mk("LISTEN", None, 10), None, {3000}),
            (mk("LISTEN", 3000, 0), None, {3000}),
            (mk("LISTEN", 3000, 99), None, {3000}),
            (mk("LISTEN", 3000, 20), None, {3000}),
            (mk("LISTEN", 4000, 10), None, {3000, 4000}),
            (mk("LISTEN", 3001, 10), None, {3000}),
            (mk("LISTEN", 2999, 10), (3000, 3005), None),
            (mk("LISTEN", 3006, 10), (3000, 3005), None),
            (mk("LISTEN", 3000, 10), None, None),
        )
    )


@pytest.mark.fast
def test_g0_w2d2_ast_exports_norm_and_lookup_mutants() -> None:
    """[W2D2] Uccide mutanti su _norm_cov_rel e _lookup_fallback_counts in ast_exports."""
    from _internal.nk_common import isolated_test_runner as ae

    assert ae._norm_cov_rel("scripts/foo.py") == "scripts/foo.py"
    assert ae._norm_cov_rel("C:\\repo\\scripts\\x.py") == "scripts/x.py"
    assert ae._norm_cov_rel("./a/b.py") == "a/b.py"

    norm_map = {
        "scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 3}},
        "scripts/zero.py": {"summary": {"num_branches": 0, "covered_branches": 0}},
    }
    assert ae._lookup_fallback_counts(norm_map, ["scripts/a.py"]) == (4, 3)
    assert ae._lookup_fallback_counts(norm_map, ["scripts/zero.py"]) is None
    assert ae._lookup_fallback_counts(norm_map, ["scripts/missing.py"]) is None


@pytest.mark.fast
def test_g0_w2d2_catalog_cache_scalar_and_priority_mutants(tmp_path: Path) -> None:
    """[W2D2] Uccide mutanti su _read_json_cached, _parse_frontmatter_scalar e get_skill_priority_keywords_map."""
    from _internal.nk_common import catalog as cat

    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"k": 1}', encoding="utf-8")
    st = cfg.stat()
    cache: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
    assert cat._read_json_cached(cfg, cache) == {"k": 1}
    cache[str(cfg)] = (st.st_mtime_ns, st.st_size, {"k": 999})
    assert cat._read_json_cached(cfg, cache) == {"k": 999}
    cache[str(cfg)] = (st.st_mtime_ns + 1, st.st_size, {"k": 888})
    assert cat._read_json_cached(cfg, cache) == {"k": 1}
    cache[str(cfg)] = (st.st_mtime_ns, st.st_size + 1, {"k": 777})
    assert cat._read_json_cached(cfg, cache) == {"k": 1}

    assert cat._parse_frontmatter_scalar("true") is True
    assert cat._parse_frontmatter_scalar("TRUE") is True
    assert cat._parse_frontmatter_scalar("false") is False

    ws = tmp_path / "cat_ws"
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(
        json.dumps({"skills_index": {"sk_idx": {"priority_keywords": ["Gamma"]}}}),
        encoding="utf-8",
    )
    sk_md = ws / ".agents" / "skills" / "sk_fm" / "SKILL.md"
    sk_md.parent.mkdir(parents=True)
    sk_md.write_text("---\npriority_keywords:\n  - Alpha\n  - alpha\n---\n", encoding="utf-8")
    assert cat.get_skill_priority_keywords_map(ws) == {"sk_fm": ("alpha",), "sk_idx": ("gamma",)}


@pytest.mark.fast
def test_g0_w2d2_commit_train_crypto_store_copy_tail_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D2] Uccide mutanti su _has_store_files, _copy_and_verify_file, _read_last_history_entry e _head_needs_crash_repair."""
    from _internal.nk_common import commit_train_store as ctc

    head_p = tmp_path / "head.json"
    hist_p = tmp_path / "hist.jsonl"
    assert ctc._has_store_files(head_p, hist_p) is False
    head_p.write_text("{}", encoding="utf-8")
    assert ctc._has_store_files(head_p, hist_p) is True
    head_p.unlink()
    hist_p.write_text("", encoding="utf-8")
    assert ctc._has_store_files(head_p, hist_p) is True

    src_p, dst_p = tmp_path / "src.bin", tmp_path / "dst.bin"
    src_p.write_bytes(b"payload-sha-check")
    ctc._copy_and_verify_file(src_p, dst_p)
    assert dst_p.read_bytes() == b"payload-sha-check"

    monkeypatch.setattr(ctc, "atomic_write_bytes", lambda *_a, **_k: (False, "fail_w"))
    with pytest.raises(OSError):
        ctc._copy_and_verify_file(src_p, dst_p)
    monkeypatch.setattr(ctc, "atomic_write_bytes", lambda d, _b, **_k: (d.write_bytes(b"bad") or True, ""))
    with pytest.raises(OSError):
        ctc._copy_and_verify_file(src_p, dst_p)

    assert ctc._read_last_history_entry(hist_p) is None
    hist_p.write_bytes(b'{"seq":1}')
    assert ctc._read_last_history_entry(hist_p) == {"seq": 1}
    exact_8192 = b'{"seq":7,"p":"' + (b"a" * (8192 - 16)) + b'"}'
    hist_p.write_bytes(exact_8192)
    assert ctc._read_last_history_entry(hist_p) == {"seq": 7, "p": "a" * (8192 - 16)}
    hist_p.write_bytes(b"\n" + exact_8192)
    assert ctc._read_last_history_entry(hist_p) is None
    hist_p.write_text('{"seq":0,"p":"' + ("x" * 9000) + '"}\n{"seq":9}\n', encoding="utf-8")
    assert ctc._read_last_history_entry(hist_p) == {"seq": 9}
    assert ctc._head_needs_crash_repair("a" * 12, tmp_path / "missing_head.json", 3, b"k" * 32) is True


@pytest.mark.fast
def test_g0_w2d2_constants_manifest_posint_alias_thresholds_mutants(tmp_path: Path) -> None:
    """[W2D2] Uccide mutanti su parse_deleted_files_manifest, _safe_pos_int, _apply_profile_aliases e load_saturation_thresholds."""
    import _internal.nk_common as cst

    del_p = tmp_path / "deleted.json"
    del_p.write_text(json.dumps({"deleted_files": ["scripts/old.py"]}), encoding="utf-8")
    assert cst.parse_deleted_files_manifest(del_p) == ["scripts/old.py"]
    assert cst.parse_deleted_files_manifest(tmp_path / "missing.json") == []

    assert cst._safe_pos_int(0, 7) == 7
    assert cst._safe_pos_int(1, 7) == 1
    assert cst._safe_pos_int(-1, 7) == 7

    profs: Dict[str, Any] = {"gen": {"cap": 5}}
    cst._apply_profile_aliases(profs, {"carb": "gen", "": "gen", "blank": ""})
    assert profs["carb"] == {"cap": 5} and "" not in profs and "blank" not in profs

    buf_esc: List[str] = []
    buf_end: List[str] = []
    assert cst._step_double_q('a\\"b', 1, 4, buf_esc, False) == (3, True) and buf_esc == ["\\", '"']
    assert cst._step_double_q("a\\", 1, 2, buf_end, False) == (2, True) and buf_end == ["\\"]

    ws = tmp_path / "cst_ws"
    cfg_p = ws / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({"profiles": {"generation": {"marker": 42}}}), encoding="utf-8")
    assert cst.load_saturation_thresholds(workspace_root=ws)["profiles"]["generation"]["marker"] == 42


@pytest.mark.fast
def test_g0_w2d2_epistemic_firewall_safe_host_and_phone_mutants() -> None:
    """[W2D2] Uccide mutanti su _is_safe_host e redact_pii_deterministic._sub_phone."""
    from _internal.nk_common import epistemic_firewall_rules as efr

    assert efr._is_safe_host("") is False
    assert efr._is_safe_host("localhost") is True
    assert efr._is_safe_host("x\\@localhost") is False

    assert efr.redact_pii_deterministic("tel: 12-34-56") == ("tel: 12-34-56", 0)
    assert efr.redact_pii_deterministic("tel: 123-4567") == ("tel: [REDACTED_PHONE]", 1)
    assert efr.redact_pii_deterministic("tel: +123456789012345") == ("tel: [REDACTED_PHONE]", 1)
    assert efr.redact_pii_deterministic("tel: +1234567890123456") == ("tel: +1234567890123456", 0)


@pytest.mark.fast
def test_g0_w2d2_grid_tia_parametrize_and_effective_exists_mutants(tmp_path: Path) -> None:
    """[W2D2] Uccide mutanti su _parametrize_mult e _effective_file_exists in grid_tia."""
    from _internal.nk_common import grid_tia as gt

    src = (
        "@skip\n"
        "@pytest.mark.parametrize('a', [1, 2])\n"
        "@parametrize('b', (10, 20, 30, 40))\n"
        "def test_multi(): pass\n"
        "@pytest.mark.parametrize('x', [])\n"
        "def test_empty(): pass\n"
        "@pytest.mark.parametrize('only_one')\n"
        "def test_one_arg(): pass\n"
        "@pytest.mark.other('a', [1, 2])\n"
        "def test_other(): pass\n"
    )
    funcs = {n.name: n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}
    assert gt._parametrize_mult(funcs["test_multi"]) == 8
    assert gt._parametrize_mult(funcs["test_empty"]) == 1
    assert gt._parametrize_mult(funcs["test_one_arg"]) == 1
    assert gt._parametrize_mult(funcs["test_other"]) == 1

    ws = tmp_path / "gt_ws"
    stg = ws / ".staging"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "live.py").write_text("x=1\n", encoding="utf-8")
    assert gt._effective_file_exists(ws, stg, set(), "") is False
    assert gt._effective_file_exists(ws, stg, set(), "scripts/live.py") is True
    assert gt._effective_file_exists(ws, stg, {"scripts/live.py"}, "scripts/live.py") is False


@pytest.mark.fast
def test_g0_w2d2_isolated_test_runner_flags_kill_and_cov_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D2] Uccide mutanti su win32_detached_flags, _kill_detached_tree e _parse_cov_totals."""
    from _internal.nk_common import isolated_test_runner as itr

    monkeypatch.setattr(itr.sys, "platform", "linux")
    assert itr.win32_detached_flags(0x10) == 0
    monkeypatch.setattr(itr.sys, "platform", "win32")
    assert itr.win32_detached_flags(0x10) == (itr.WIN32_DETACHED_FLAGS | 0x10)

    seen_runs: List[List[str]] = []
    seen_ps: List[int] = []

    class _FakeProc:
        def __init__(self, pid: int) -> None:
            seen_ps.append(pid)

        def children(self, recursive: bool = False) -> List[Any]:
            return []

        def kill(self) -> None:
            return None

    monkeypatch.setattr(itr.subprocess, "run", lambda cmd, **_k: seen_runs.append(list(cmd)))
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(Process=_FakeProc, Error=RuntimeError))
    itr._kill_detached_tree(0)
    itr._kill_detached_tree(-1)
    assert (seen_runs, seen_ps) == ([], [])
    itr._kill_detached_tree(1)
    assert (seen_ps, len(seen_runs)) == ([1], 1)

    cov_empty = tmp_path / "cov_empty.json"
    cov_empty.write_text('{"totals": {}}', encoding="utf-8")
    cov_bad = tmp_path / "cov_bad.json"
    cov_bad.write_text('{"totals": "bad"}', encoding="utf-8")
    cov_ok = tmp_path / "cov_ok.json"
    cov_ok.write_text(
        json.dumps({"totals": {"num_statements": 8, "covered_lines": 2, "num_branches": 4, "covered_branches": 1}}),
        encoding="utf-8",
    )
    assert itr._parse_cov_totals(cov_empty) is None
    assert itr._parse_cov_totals(cov_bad) is None
    assert itr._parse_cov_totals(cov_ok) == {
        "statement_coverage_pct": 25.0,
        "true_branch_coverage_pct": 25.0,
        "combined_coverage_pct": 0.0,
    }


@pytest.mark.fast
def test_g0_w2d2_lane_leases_active_dot_tmp_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D2] Uccide mutanti su is_active_2pc_dot_tmp in lane_leases."""
    from _internal.nk_common import lane_leases as ll

    ws = tmp_path / "ll_ws"
    tmp_f = ws / "scripts" / ".staging_a.py.tx_123.tmp"
    plain_f = ws / "scripts" / "plain.tmp"
    tmp_f.parent.mkdir(parents=True)
    tmp_f.write_text("x=1\n", encoding="utf-8")
    plain_f.write_text("x=1\n", encoding="utf-8")
    os.utime(tmp_f, (1000.0, 1000.0))
    monkeypatch.setattr(ll, "_active_leased_write_sets", lambda _r, _reg: {"scripts/a.py"})
    monkeypatch.setattr(ll.time, "time", lambda: 1005.0)

    assert ll.is_active_2pc_dot_tmp(plain_f, ws, now_ts=1005.0) is False
    assert ll.is_active_2pc_dot_tmp(tmp_f, ws, now_ts=1005.0, max_age_sec=15.0) is True
    assert ll.is_active_2pc_dot_tmp(tmp_f, ws, now_ts=1000.0, max_age_sec=15.0) is True
    assert ll.is_active_2pc_dot_tmp(tmp_f, ws, now_ts=None, max_age_sec=15.0) is True
    assert ll.is_active_2pc_dot_tmp(tmp_f, ws, now_ts=999.0, max_age_sec=15.0) is False
    assert ll.is_active_2pc_dot_tmp(tmp_f, ws, now_ts=1015.0, max_age_sec=15.0) is False


@pytest.mark.fast
def test_g0_w2d2_ledger_runtime_pid_alive_and_live_lock_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D2] Uccide mutanti su PIDFileLock._is_pid_alive e _should_keep_live_lock."""
    from _internal.nk_common import ledger_runtime as lr

    assert lr.PIDFileLock._is_pid_alive(0) is False
    assert lr.PIDFileLock._is_pid_alive(-5) is False

    monkeypatch.setattr(lr, "_active_kernel32", lambda: None)
    monkeypatch.setattr(lr.os, "kill", lambda p, _s: None if p == 1 else (_ for _ in ()).throw(OSError()))
    assert lr.PIDFileLock._is_pid_alive(1) is True

    monkeypatch.setattr(lr.time, "time", lambda: 2000.0)
    lock = lr.PIDFileLock(tmp_path / "l.lock", stale_timeout_sec=30.0)
    monkeypatch.setattr(lock, "_is_pid_alive", lambda p: p == 101)
    assert lock._should_keep_live_lock(json.dumps({"pid": 101, "nonce": "n2", "timestamp": 1990.0}), (101, "n1", 1980.0)) is True
    assert lock._should_keep_live_lock(json.dumps({"pid": 101, "nonce": "n2", "timestamp": 1900.0}), (101, "n1", 1980.0)) is False


@pytest.mark.fast
def test_g0_w2d2_nvme_base_cache_evict_and_stats_mutants(tmp_path: Path) -> None:
    """[W2D2] Uccide mutanti su RepoSnapshotCache._evict_if_full e get_text_and_ast."""
    from collections import OrderedDict
    from _internal.nk_common import nvme_base_cache as nbc

    cache = nbc.RepoSnapshotCache(max_entries=64)
    store: OrderedDict[str, int] = OrderedDict((f"k{i}", i) for i in range(64))
    cache._evict_if_full(store, incoming_key="k0")
    assert (len(store), "k0" in store) == (64, True)
    cache._evict_if_full(store, incoming_key="new_k")
    assert (len(store), "k0" in store) == (63, False)
    store["k64"] = 64
    cache._evict_if_full(store, incoming_key=None)
    assert (len(store), "k1" in store) == (63, False)

    f1 = tmp_path / "m1.py"
    f2 = tmp_path / "m2.py"
    f1.write_text("x = 1\n", encoding="utf-8")
    f2.write_text("y = 2\n", encoding="utf-8")
    cache.get_text_and_ast(f1)
    cache.get_text_and_ast(f2)
    cache.get_text_and_ast(f1)
    assert (cache._stats["file_misses"], cache._stats["file_hits"]) == (2, 1)


@pytest.mark.fast
def test_g0_w2d2_parallel_cli_ops_budget_and_slots_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D2] Uccide mutanti su _resolve_budget_path, compute_fair_worker_budget e _load_slots."""
    from _internal.nk_common import command_ledger as pco

    cand = tmp_path / "sub" / "worker_budget.json"
    cand.parent.mkdir(parents=True)
    monkeypatch.setattr(pco, "is_reparse_entry", lambda p: p == cand)
    with pytest.raises(OSError):
        pco._resolve_budget_path(cand)
    monkeypatch.setattr(pco, "is_reparse_entry", lambda p: p == cand.parent)
    with pytest.raises(OSError):
        pco._resolve_budget_path(cand)
    monkeypatch.setattr(pco, "is_reparse_entry", lambda _p: False)
    assert pco._resolve_budget_path(cand) == cand.resolve()

    assert pco.compute_fair_worker_budget(2, 1, cap=4) == 2
    assert pco.compute_fair_worker_budget(1, 1, cap=4) == 1

    slots_ok = tmp_path / "slots_ok.json"
    slots_ok.write_text(json.dumps({"version": 1, "slots": {"s1": {"pid": 12}}}), encoding="utf-8")
    slots_bad = tmp_path / "slots_bad.json"
    slots_bad.write_text(json.dumps({"version": 1, "slots": ["bad"]}), encoding="utf-8")
    assert pco._load_slots(slots_ok) == {"version": 1, "slots": {"s1": {"pid": 12}}}
    assert pco._load_slots(slots_bad) == {"version": 1, "slots": {}}
    assert pco._load_slots(tmp_path / "missing_slots.json") == {"version": 1, "slots": {}}


@pytest.mark.fast
def test_g0_w2d2_prompt_linter_core_ap2b_and_ap7_mutants() -> None:
    """[W2D2] Uccide mutanti su _line_has_unnegated_native_invoke, _has_write_grant_for_ap2b e _has_unsharded_web_burst_for_ap7."""
    from _internal.nk_common import prompt_linter_core as plc

    assert plc._line_has_unnegated_native_invoke("invoke_subagent(nk-builder-agent)") is True
    assert plc._line_has_unnegated_native_invoke("invoke_subagent('self')") is True
    assert plc._line_has_unnegated_native_invoke("invoke_subagent(nk-oracle-evaluator)") is False
    assert plc._line_has_unnegated_native_invoke("non usare invoke_subagent(nk-builder-agent)") is False

    assert plc._has_write_grant_for_ap2b("define_subagent(\n  enable_write_tools=true\n)") is True
    assert plc._has_write_grant_for_ap2b("non usare invoke_subagent\ndefine_subagent(\n  enable_write_tools=true\n)") is False

    assert plc._has_unsharded_web_burst_for_ap7("usa search_web e tavily con 10 query", "usa search_web e tavily con 10 query") is False
    assert plc._has_unsharded_web_burst_for_ap7("usa search_web e tavily con 11 query", "usa search_web e tavily con 11 query") is True


@pytest.mark.fast
def test_g0_w2d2_report_signing_sha_tree_and_tail_mutants(tmp_path: Path) -> None:
    """[W2D2] Uccide mutanti su sha256_lf_file, hash_tree_manifest e read_last_nonempty_line."""
    from _internal.nk_common import command_ledger as rs

    f_crlf = tmp_path / "crlf.txt"
    f_crlf.write_bytes(b"a\r\nb\r\n")
    exp_sha = hashlib.sha256(b"a\nb\n").hexdigest()
    assert rs.sha256_lf_file(f_crlf) == exp_sha

    tree = tmp_path / "tree"
    (tree / "__pycache__").mkdir(parents=True)
    (tree / ".pytest_cache").mkdir(parents=True)
    keep_f = tree / "keep.py"
    keep_f.write_bytes(b"a\r\nb\r\n")
    (tree / "skip.txt").write_bytes(b"skip\n")
    (tree / "__pycache__" / "bad.py").write_bytes(b"bad\n")
    (tree / ".pytest_cache" / "bad2.py").write_bytes(b"bad2\n")
    exp_manifest = hashlib.sha256(json.dumps({"tree/keep.py": exp_sha}, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()
    assert rs.hash_tree_manifest(tree, tmp_path, (".py",)) == exp_manifest

    one_b = tmp_path / "one.txt"
    one_b.write_bytes(b"x")
    empty_b = tmp_path / "empty.txt"
    empty_b.write_bytes(b"")
    multi_b = tmp_path / "multi.txt"
    multi_b.write_text("first\n" + (" " * 30) + "\nlast_line\n\n  ", encoding="utf-8")
    assert rs.read_last_nonempty_line(one_b) == "x"
    assert rs.read_last_nonempty_line(empty_b) == ""
    assert rs.read_last_nonempty_line(multi_b, chunk_size=16) == "last_line"


@pytest.mark.fast
def test_g0_w2d2_win32_mutex_wal_dirs_and_safe_dir_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D2] Uccide mutanti su get_scoped_wal_dirs e _is_safe_wal_dir in win32_mutex."""
    from _internal.nk_common import nvme_storage_guards as wm

    ws = tmp_path / "wm_ws"
    tmp_env = tmp_path / "tmp_env"
    temp_env = tmp_path / "temp_env"
    fb_env = tmp_path / "fb_env"
    monkeypatch.setattr(wm.tempfile, "gettempdir", lambda: str(fb_env))

    monkeypatch.setenv("TEMP", "")
    monkeypatch.setenv("TMP", str(tmp_env))
    assert wm.get_scoped_wal_dirs([ws])[1].parent == tmp_env / "nk_2pc_wal"

    monkeypatch.setenv("TEMP", str(temp_env))
    monkeypatch.setenv("TMP", "")
    assert wm.get_scoped_wal_dirs([ws])[1].parent == temp_env / "nk_2pc_wal"

    monkeypatch.setenv("TEMP", "")
    monkeypatch.setenv("TMP", "")
    assert wm.get_scoped_wal_dirs([ws])[1].parent == fb_env / "nk_2pc_wal"

    real_dir = tmp_path / "wal_ok"
    real_dir.mkdir()
    real_file = tmp_path / "wal_file"
    real_file.write_text("x", encoding="utf-8")
    assert wm._is_safe_wal_dir(tmp_path / "missing_wal") is False
    assert wm._is_safe_wal_dir(real_file) is False
    assert wm._is_safe_wal_dir(real_dir) is True


def test_g0_w2d2_io_kernel32_move_and_retry_mutants(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2d2] Copre _get_kernel32_move e _move_file_ex_with_retry (L281/282/310/319) in nk_common.io."""
    import ctypes
    from _internal.nk_common import io as nk_io

    monkeypatch.setattr(nk_io, "_KERNEL32_MOVE_CACHE", "CACHED_K32")
    assert nk_io._get_kernel32_move() == "CACHED_K32"

    fake_dll = SimpleNamespace(MoveFileExW=SimpleNamespace(), GetLastError=SimpleNamespace())
    monkeypatch.setattr(nk_io, "_KERNEL32_MOVE_CACHE", None)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: fake_dll)
    assert nk_io._get_kernel32_move() is fake_dll

    replaced: list[tuple[str, str]] = []
    fake_k32 = SimpleNamespace(MoveFileExW=lambda *_a: False, GetLastError=lambda: 5)
    fake_os = SimpleNamespace(replace=lambda s, d: replaced.append((s, d)))
    fake_time = SimpleNamespace(sleep=lambda _s: None)
    assert nk_io._move_file_ex_with_retry("s", "d", 1, fake_os, fake_time, fake_k32, get_last_error_fn=lambda: 0) is True
    assert replaced == [("s", "d")]
    assert nk_io._move_file_ex_with_retry("s", "d", 1, fake_os, fake_time, fake_k32, get_last_error_fn=None) is False

    ubounds: list[tuple[float, float]] = []
    monkeypatch.setattr(nk_io.random, "uniform", lambda a, b: ubounds.append((a, b)) or 0.0)
    assert nk_io._move_file_ex_with_retry("s", "d", 2, fake_os, fake_time, fake_k32, get_last_error_fn=None) is False
    assert [round(b, 4) for _, b in ubounds] == [0.08, 0.128]


def test_g0_w2d2_io_shadow_swap_tag_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2d2] Copre _shadow_swap_replace L349 (BinOpFlip time*1000) in nk_common.io."""
    from _internal.nk_common import io as nk_io

    seen_shadow: list[str] = []
    src, dst = tmp_path / "s.txt", tmp_path / "d.txt"
    src.write_text("hi", encoding="utf-8")
    monkeypatch.setattr(nk_io.shutil, "copy2", lambda _s, dp: seen_shadow.append(Path(dp).name))
    fake_os = SimpleNamespace(getpid=lambda: 42, replace=lambda *_a: None)
    fake_time = SimpleNamespace(time=lambda: 1.5, sleep=lambda _s: None)
    assert nk_io._shadow_swap_replace(src, dst, str(dst), 1, fake_os, fake_time) is True
    assert seen_shadow == [".shadow_d.txt_42_1500.tmp"]


@pytest.mark.fast
def test_g0_w2d3_io_long_path_and_unlink_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D3] Uccide mutanti su win_long_path e unlink_with_retry."""
    from _internal.nk_common import io as nk_io

    long_posix = "/" + ("a" * 250)
    with monkeypatch.context() as mp:
        mp.setattr(nk_io.os, "name", "posix")
        got_posix = nk_io.win_long_path(long_posix)
        mp.setattr(nk_io.os, "name", "nt")
        mp.setattr(nk_io.os.path, "abspath", lambda s: s)
        p240 = nk_io.win_long_path("C:\\" + ("a" * 237))
        p239 = nk_io.win_long_path("C:\\" + ("a" * 236))
    assert (
        nk_io.win_long_path("\\\\?\\C:\\tmp\\x.txt"),
        got_posix is not None and got_posix.as_posix(),
        str(p240).startswith("\\\\?\\"),
        str(p239).startswith("\\\\?\\"),
    ) == (Path("\\\\?\\C:\\tmp\\x.txt"), long_posix, True, False)

    f_retry = tmp_path / "retry.txt"
    f_retry.write_text("x", encoding="utf-8")
    orig_unlink, attempts = Path.unlink, []

    def _flaky_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "retry.txt":
            attempts.append(1)
            if len(attempts) == 1:
                raise PermissionError(13, "busy")
        orig_unlink(self, missing_ok=missing_ok)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", _flaky_unlink)
        res_retry = nk_io.unlink_with_retry(f_retry, delays=(0.0,))
    assert (nk_io.unlink_with_retry(tmp_path / "absent.txt"), res_retry, len(attempts), f_retry.exists()) == (True, True, 2, False)


@pytest.mark.fast
def test_g0_w2d3_io_write_fd_and_storage_guard_mutants(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti su _write_fd_payload e is_win32_handle_valid."""
    from _internal.nk_common import io as nk_io, nvme_storage_guards as nsg

    seen_chunks: List[bytes] = []
    fsynced: List[int] = []
    closed: List[int] = []

    def _fake_write(_fd: int, data: Any) -> int:
        seen_chunks.append(bytes(data))
        if len(seen_chunks) >= 3:
            raise OSError("loop_guard")
        return 2 if len(seen_chunks) == 1 else 3

    with monkeypatch.context() as mp:
        mp.setattr(nk_io.os, "write", _fake_write)
        mp.setattr(nk_io.os, "fsync", lambda fd: fsynced.append(fd))
        mp.setattr(nk_io.os, "close", lambda fd: closed.append(fd))
        nk_io._write_fd_payload(77, b"abcde", True)
        mp.setattr(nsg.sys, "platform", "linux")
        lin = (nsg.is_win32_handle_valid(None), nsg.is_win32_handle_valid(0))
        mp.setattr(nsg.sys, "platform", "win32")
        win = (
            nsg.is_win32_handle_valid(None), nsg.is_win32_handle_valid(True),
            nsg.is_win32_handle_valid(-1), nsg.is_win32_handle_valid(0), nsg.is_win32_handle_valid(1),
        )
    assert (seen_chunks, fsynced, closed, lin, win) == ([b"abcde", b"cde"], [77], [77], (True, True), (False, False, False, False, True))


@pytest.mark.fast
def test_g0_w2d3_nvme_cache_and_tas_ssot_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D3] Uccide mutanti su _is_cached_file_fresh, safe_rmtree, parse_deleted_files_manifest, junit e _is_entry_expired_subsec."""
    import math
    from _internal.nk_common import nvme_base_cache as nbc, tas_ssot_io as tio

    src_f, dst_f = tmp_path / "src.txt", tmp_path / "dst.txt"
    src_f.write_bytes(b"AAAA")
    dst_f.write_bytes(b"BBBB")
    mt_ns = 1_700_000_000_000_000_000
    os.utime(src_f, ns=(mt_ns, mt_ns))
    os.utime(dst_f, ns=(mt_ns, mt_ns))
    dst_mt = int(dst_f.stat(follow_symlinks=False).st_mtime_ns)
    with monkeypatch.context() as mp:
        mp.setattr(nbc.time, "time_ns", lambda: dst_mt + 1_000_000)
        assert nbc._is_cached_file_fresh(src_f, dst_f, dst_mt, 4) is False
        dst_f.write_bytes(b"AAAA")
        os.utime(dst_f, ns=(dst_mt, dst_mt))
        assert nbc._is_cached_file_fresh(src_f, dst_f, dst_mt, 4) is True

    rm_dir = tmp_path / "rm_dir"
    rm_dir.mkdir()
    rm_calls: List[int] = []
    fail_limit = 4

    def _flaky_rmtree(p: Path, **_kw: Any) -> None:
        rm_calls.append(1)
        if len(rm_calls) <= fail_limit:
            raise OSError("locked")
        Path(p).rmdir()

    with monkeypatch.context() as mp:
        mp.setattr(nbc.time, "sleep", lambda _s: None)
        mp.setattr(nbc.shutil, "rmtree", _flaky_rmtree)
        assert nbc.safe_rmtree(rm_dir) is True
        assert len(rm_calls) == 5
        rm_dir.mkdir()
        rm_calls.clear()
        fail_limit = 5
        assert nbc.safe_rmtree(rm_dir) is False
        assert len(rm_calls) == 5

    del_bad, del_ok = tmp_path / "del_bad.json", tmp_path / "del_ok.json"
    del_bad.write_text('{"deleted_files": "not_a_list"}', encoding="utf-8")
    del_ok.write_text('{"deleted_files": [" scripts/a.py "]}', encoding="utf-8")
    with pytest.raises(ValueError, match="Formato invalido"):
        tio.parse_deleted_files_manifest(del_bad)
    assert tio.parse_deleted_files_manifest(del_ok) == ["scripts/a.py"]

    j_skip, j_one, j_frac = tmp_path / "j_skip.xml", tmp_path / "j_one.xml", tmp_path / "j_frac.xml"
    j_skip.write_text('<testsuite tests="1" failures="0" errors="0" skipped="1" time="0.1"/>', encoding="utf-8")
    j_one.write_text('<testsuite tests="1" failures="0" errors="0" skipped="0" time="0.2"/>', encoding="utf-8")
    j_frac.write_text('<testsuite tests="3" failures="1" errors="0" skipped="0" time="0.3"/>', encoding="utf-8")
    assert tio.parse_junit_xml_summary(j_skip)["pass_rate_pct"] == 0.0
    assert tio.parse_junit_xml_summary(j_one)["pass_rate_pct"] == 100.0
    assert tio.parse_junit_xml_summary(j_frac)["pass_rate_pct"] == 66.67

    with monkeypatch.context() as mp:
        mp.setattr(tio.time, "time", lambda: 100.0)
        assert tio._is_entry_expired_subsec({"report_signature": {"issued_at": True}}, 10.0) is True
        assert tio._is_entry_expired_subsec({"report_signature": {"issued_at": math.nan}}, 10.0) is True
        assert tio._is_entry_expired_subsec({"report_signature": {"issued_at": 95.0}}, 10.0) is False
        assert tio._is_entry_expired_subsec({"report_signature": {"issued_at": 80.0}}, 10.0) is True


@pytest.mark.fast
def test_g0_w2d3_catalog_and_prompt_linter_mutants(tmp_path: Path) -> None:
    """[W2D3] Uccide mutanti su load_domain_shard, load_all_domain_shards, _has_unguarded_server_start_for_ap7 e evaluate_ap_rules."""
    from _internal.nk_common import catalog as cat, prompt_linter_core as plc

    ws = tmp_path / "cat_ws"
    shards_dir = ws / "nk_genome" / "shards"
    shards_dir.mkdir(parents=True)
    for idx in range(8):
        (shards_dir / f"DOM-0{idx}.json").write_text(json.dumps({"idx": idx}), encoding="utf-8")
    cat.clear_catalog_cache()
    try:
        assert cat.load_domain_shard("", workspace_root=ws) == {}
        assert cat.load_domain_shard("DOM-00", workspace_root=ws) == {"idx": 0}
        loaded = cat.load_all_domain_shards(workspace_root=ws)
        assert sorted(loaded.keys()) == [f"DOM-0{i}" for i in range(7)]
        assert loaded["DOM-06"] == {"idx": 6}
    finally:
        cat.clear_catalog_cache()

    assert plc._has_unguarded_server_start_for_ap7("avvia il server", "avvia il server") is True
    assert plc._has_unguarded_server_start_for_ap7("avvia il server con safe_cleanup_dev_servers.py", "avvia il server con safe_cleanup_dev_servers.py") is False
    assert plc._has_unguarded_server_start_for_ap7("avvia il server con platform_runner.py", "avvia il server con platform_runner.py") is True
    assert plc._has_unguarded_server_start_for_ap7("avvia il server con --cleanup-dev-servers", "avvia il server con --cleanup-dev-servers") is True
    assert plc._has_unguarded_server_start_for_ap7("avvia il server con platform_runner.py --cleanup-dev-servers", "avvia il server con platform_runner.py --cleanup-dev-servers") is False

    p_1500 = "!diretto " + ("x" * (1500 - len("!diretto ")))
    p_1501 = "!diretto " + ("x" * (1501 - len("!diretto ")))
    codes = lambda s: {v["code"] for v in plc.evaluate_ap_rules(s)["violations"]}
    assert "AP-1" not in codes(p_1500)
    assert "AP-1" in codes(p_1501)
    assert "AP-1" not in codes("!diretto FASE 1")
    assert "AP-1" in codes("!diretto FASE 1 FASE 2")
    assert "AP-10" not in codes("vietato dire puoi usare /goal\naltro testo")
    assert "AP-10" in codes("vietato\npuoi usare /goal")


@pytest.mark.fast
def test_g0_w2d3_platform_runner_staging_and_holdout_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D3] Uccide mutanti su _collect_staged_changed_grid e _tree_has_holdout_path."""
    from _internal import platform_runner as pr

    ws = tmp_path / "pr_ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "lane_1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "root.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "lane_1" / "scripts" / "l1.py").write_text("y = 2\n", encoding="utf-8")

    assert pr._collect_staged_changed_grid(ws, None) == ["scripts/root.py"]
    assert pr._collect_staged_changed_grid(ws, "   ") == ["scripts/root.py"]
    assert pr._collect_staged_changed_grid(ws, "lane_1") == ["scripts/l1.py"]
    assert pr._collect_staged_changed_grid(tmp_path / "empty_ws", None) == []

    ok_f = ws / "scripts" / "ok.py"
    ho_f = ws / "tests" / "holdout" / "ho.py"
    rep_dir = ws / "rep_holdout"
    ok_f.parent.mkdir(parents=True)
    ho_f.parent.mkdir(parents=True)
    rep_dir.mkdir()
    ok_f.write_text("x = 1\n", encoding="utf-8")
    ho_f.write_text("x = 1\n", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(pr, "is_reparse_entry", lambda p: Path(p) == rep_dir)
        assert pr._tree_has_holdout_path(ws, rep_dir) is False
        assert pr._tree_has_holdout_path(ws, ok_f) is False
        assert pr._tree_has_holdout_path(ws, ho_f) is True


@pytest.mark.fast
def test_g0_w2d3_schemas_dag_and_ipc_mutants() -> None:
    """[W2D3] Uccide mutanti su schemas.__init__ e nk_ipc_contracts."""
    import schemas as sc

    node = sc.TaskDAGNode.create("t1", "build", "NK-Builder-Agent", payload={"k": 1})
    assert (
        sc._attach_optional_dag_fields({"a": 1}, None, [], None),
        sc._attach_optional_dag_fields({"a": 1}, "l1", ["x.py"], "/r"),
        node.verify_integrity("0" * 64),
        node.verify_integrity("1" * 64),
        node.model_copy(update={"payload": {"k": 2}}).verify_integrity("0" * 64),
    ) == ({"a": 1}, {"a": 1, "lane_id": "l1", "declared_write_set": ["x.py"], "target_repo_root": "/r"}, True, False, False)

    h64 = "a" * 64
    grant = sc.SessionAuthGrantV1(
        grant_id="gr1", conv_id="cid_ok", repo_hash12="0123456789ab",
        user_prompt_sha256=h64, plan_sha256=h64, scope_prefixes=("tests/",),
        issued_at=100.0, expires_at=200.0, hmac_sha256=h64,
    )
    q_state = sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_ok", used_promotions=1, max_promotions=2, updated_at=10.0)
    assert (
        grant.conv_id,
        q_state.used_promotions,
        grant._validate_expiry_window() is grant,
        q_state._validate_promotion_quota() is q_state,
    ) == ("cid_ok", 1, True, True)
    with pytest.raises(ValidationError):
        sc.SessionAuthGrantV1(**{**grant.model_dump(), "conv_id": "default_x"})
    with pytest.raises(ValidationError):
        sc.SessionAuthGrantV1(**{**grant.model_dump(), "expires_at": 100.0})
    with pytest.raises(ValidationError):
        sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_ok", used_promotions=3, max_promotions=2, updated_at=10.0)


@pytest.mark.fast
def test_g0_w2d3_schemas_test_grid_and_shard_mutants(tmp_path: Path) -> None:
    """[W2D3] Uccide mutanti su schemas.test_grid_contracts."""
    import schemas as sc

    list(map(lambda r: (tmp_path / r).write_text("ok\n", encoding="utf-8"), ("t1", "t2", "t3", "t4", "t5")))
    grids = {
        gid: sc.GridSpec(
            grid_id=gid, name=f"Grid {gid}", script_globs=("scripts/*.py",),
            fast_files=("tests/test_g0_p0_fast.py",), integration_files=("tests/int.py",),
            fail_closed_full_grid=(gid == "G0"),
        )
        for gid in sc.CANONICAL_GRID_IDS
    }
    contracts = tuple(
        sc.ContractSpec(
            contract_id=f"C-{i:03d}", grid_id=sc.CANONICAL_GRID_IDS[i % 7], title=f"Contract {i}",
            target_scripts=("scripts/*.py", "scripts/missing_target.py") if i == 0 else ("scripts/*.py",),
        )
        for i in range(35)
    )
    manifest = sc.TestGridManifestV1(
        canonical_preserve_files=("a", "b", "c", "d"),
        fail_closed_triggers=("t1", "t2", "t3", "t4", "t5"),
        grids=grids, contracts=contracts,
    )
    assert (manifest.validate_paths_exist(tmp_path), sc.DomainShardContract(domain_id="DOM-00", docs_and_setup_index={"a": 1}, plugin_mirrors=["p"]).domain_id) == (["scripts/missing_target.py"], "DOM-00")
    with pytest.raises(ValidationError):
        sc.DomainShardContract(domain_id="DOM-00", docs_and_setup_index={"a": 1}, plugin_mirrors=None)
    with pytest.raises(ValidationError):
        sc.DomainShardContract(domain_id="DOM-00", docs_and_setup_index=None, plugin_mirrors=["p"])


@pytest.mark.fast
def test_g0_w2d3_shadowed_mod_and_l0_z2_flush_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti residui su _internal.nk_common._is_shadowed_mod e session_grant_store."""
    import os
    import _internal.nk_common as nk_c
    import _internal.nk_common.session_grant_store as sgs

    stg = tmp_path / "stg"
    stg.mkdir()
    (stg / "io.py").write_text("# x\n", encoding="utf-8")
    out_f = tmp_path / "prod" / "io.py"
    out_f.parent.mkdir()
    out_f.write_text("# p\n", encoding="utf-8")
    norm_p = os.path.normcase(os.path.realpath(str(stg))) + os.sep
    mod_out = type("M", (), {"__file__": str(out_f)})()

    assert nk_c._is_shadowed_mod(nk_c.__name__, mod_out, "nk.", str(stg), norm_p) is False
    assert nk_c._is_shadowed_mod("xx.io", mod_out, "nk.", str(stg), norm_p) is False
    assert nk_c._is_shadowed_mod("nk.io", mod_out, "nk.", str(stg), norm_p) is True
    assert sgs._verify_l0_sig_obj({"l0_signature": "bad"}, b"k", "cid_1", "a" * 12) is False

    scr = tmp_path / "scr.py"
    tp = tmp_path / "tp.jsonl"
    scr.write_text("pass\n", encoding="utf-8")
    tp.write_text("{}\n", encoding="utf-8")
    lp = tmp_path / "latch.json"
    cmds: list[list[str]] = []
    monkeypatch.setattr(sgs, "_spawn_deferred_z2_proc", lambda cmd, rr: cmds.append(list(cmd)))

    for tv in (1, 0):
        lp.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(
            sgs, "_load_verified_deferred_z2",
            lambda _lp, _rr, _h, _kp, turn_v=tv: (str(tp), "cid_ok", str(scr), "MS-1", turn_v, str(tmp_path)),
        )
        assert sgs._flush_single_deferred_z2(lp, tmp_path, "h" * 12, None) is True

    assert ("--auto-checkpoint" in cmds[0] and "--turn" in cmds[0]) is True
    assert ("--compact-checkpoint" in cmds[1] and "--turn" not in cmds[1]) is True


