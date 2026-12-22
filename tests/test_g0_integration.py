# -*- coding: utf-8 -*-
"""Test Grid G0 Integration L2 consolidati (C-002..C-010, C-071, C-072, C-078, C-079) con sottoprocessi e NVMe."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Tuple

import pytest

from tests.conftest import (
    WORKSPACE_ROOT,
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)
from tests.fakes.sovereign_fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.grid_g0]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _mk_reparse_dir(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _build_mini_tia_ws(base_dir: Path) -> Path:
    ws = base_dir / "mini_tia_ws"
    manifest_dst = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    manifest_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json", manifest_dst)
    scripts_dir = ws / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("__init__.py", "platform_runner.py", "nk_session_bootstrap.py"):
        (scripts_dir / fname).write_text('"""stub."""\n', encoding="utf-8")
    return ws


def _build_mini_caps_ws(tmp_path: Path) -> Path:
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    ws = tmp_path / "mini_caps_ws"
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    for fn in ("__init__.py", "ok.py", "platform_runner.py", "nk_session_bootstrap.py"):
        (ws / "scripts" / fn).write_text("X = 1\n", encoding="utf-8")
    triggers = ("pytest.ini", "scripts/ok.py", "nk_tracking/oracle_lock.json", "nk_tracking/governance_lock.json", ".agents/AGENTS.md")
    for rel in triggers:
        fp = ws / rel
        if not fp.exists():
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text("# stub\n", encoding="utf-8")
    contracts, grids, cid_num = [], {}, 1
    for gid in CANONICAL_GRID_IDS:
        f_rel = "tests/test_g0_p0_fast.py" if gid == "G0" else f"tests/test_{gid.lower()}_fast.py"
        i_rel = f"tests/test_{gid.lower()}_integration.py"
        c_tags = [f"C-{cid_num + k:03d}" for k in range(5)]
        for c_id in c_tags:
            contracts.append({"contract_id": c_id, "grid_id": gid, "title": f"Contract {c_id}", "target_scripts": ["scripts/ok.py"], "tier": "L1", "p0_pinned": gid == "G0"})
        cid_num += 5
        globs = ["scripts/nk_session_bootstrap.py"] if gid == "G3" else (["scripts/platform_runner.py"] if gid == "G0" else ["scripts/ok.py"])
        grids[gid] = {"grid_id": gid, "name": f"Grid {gid}", "cap_per_grid": 150, "script_globs": globs, "fast_files": [f_rel], "integration_files": [i_rel], "stress_files": [], "fail_closed_full_grid": gid == "G0"}
        for p_rel, cnt in ((f_rel, 5), (i_rel, 1)):
            fp = ws / p_rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            stubs = "".join(f"def test_{gid.lower()}_s{k}():\n    assert True\n" for k in range(cnt))
            fp.write_text(f'"""{" ".join(c_tags)}"""\n{stubs}', encoding="utf-8")
    man_dst = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    man_dst.parent.mkdir(parents=True, exist_ok=True)
    man_dst.write_text(json.dumps({"schema_version": "5.0.0-GRID7", "always_on_p0_file": "tests/test_g0_p0_fast.py", "canonical_preserve_files": ["a", "b", "c", "d"], "fail_closed_triggers": list(triggers), "grids": grids, "contracts": contracts}), encoding="utf-8")
    return ws


@pytest.fixture
def isolated_runner_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path, Path]:
    """Prepara mini workspace pytest, progetto sibling e workspace TIA per isolated_test_runner."""
    mini_ws = tmp_path / "mini_ws"
    (mini_ws / "tests").mkdir(parents=True, exist_ok=True)
    (mini_ws / ".staging/tests").mkdir(parents=True, exist_ok=True)
    (mini_ws / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
    (mini_ws / "tests/__init__.py").write_text("", encoding="utf-8")
    (mini_ws / "tests/test_sample.py").write_text("def test_overlay_ver() -> None:\n    val = 'prod'\n    assert val == 'staged'\n", encoding="utf-8")
    (mini_ws / ".staging/tests/test_sample.py").write_text("def test_overlay_ver() -> None:\n    val = 'staged'\n    assert val == 'staged'\n", encoding="utf-8")

    parent = tmp_path / "NK_Proget_Locale"
    ws_s, sib = parent / "AppA", parent / "AppB"
    for root in (ws_s, sib):
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
        (root / ".staging" / "scripts").mkdir(parents=True)
        (root / ".staging" / "scripts" / "s.py").write_text("S = 1\n", encoding="utf-8")

    tia_ws = _build_mini_tia_ws(tmp_path / "tia_iso")
    (tia_ws / "scripts" / "vibe_sprint_router.py").write_text('"""stub."""\n', encoding="utf-8")
    return tmp_path, mini_ws, parent, ws_s, tia_ws


@pytest.fixture
def overlay_cli_ws(tmp_path: Path) -> Tuple[Path, Path, Path]:
    """Prepara workspace overlay staging e mini workspace TIA per platform_runner CLI."""
    ov_ws = tmp_path / "ov_ws"
    (ov_ws / "scripts").mkdir(parents=True)
    (ov_ws / ".staging" / "scripts").mkdir(parents=True)
    (ov_ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ov_ws / "scripts" / "ov_mod.py").write_text("VAL = 'prod'\n", encoding="utf-8")
    (ov_ws / ".staging" / "scripts" / "ov_mod.py").write_text("VAL = 'staged'\n", encoding="utf-8")
    mini_ws = _build_mini_tia_ws(tmp_path)
    return tmp_path, ov_ws, mini_ws


@pytest.fixture
def lane_dag_ws(isolated_nk_env: Path) -> Tuple[Path, Path, Path, Path]:
    """Prepara repo 2PC/lanes, plans.json e stale_par sotto isolated_nk_env."""
    repo = isolated_nk_env / "repo_pco"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "m_a.py").write_text("from m_b import f_b\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "lb" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "la" / "scripts" / "m_a.py").write_text("from m_b import f_b\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "lb" / "scripts" / "m_b.py").write_text("def f_b():\n    return 1\n", encoding="utf-8")
    plan_f = isolated_nk_env / "plans.json"
    plan_f.write_text(json.dumps({"l1": ["scripts/a.py"], "l2": ["scripts/a.py"]}), encoding="utf-8")
    stale_d = isolated_nk_env / "nk_sys_tmp" / "stale_par"
    stale_d.mkdir(parents=True)
    return isolated_nk_env, repo, plan_f, stale_d


@pytest.fixture
def ol_sgs_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path]:
    """Prepara directory oracle_lock e repository queue/session_grant."""
    ol_dir = tmp_path / "ol_pkg" / "tests"
    ol_dir.mkdir(parents=True)
    (ol_dir / "t.py").write_bytes(b"a\r\nb\r\n")
    (ol_dir.parent / "sib.py").write_text("S = 1\n", encoding="utf-8")
    repo = tmp_path / "repo_q_sgs"
    (repo / "scripts").mkdir(parents=True)
    return tmp_path, ol_dir, ol_dir.parent / "oracle_lock.json", repo


@pytest.fixture
def catalog_runtime_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path]:
    """Prepara workspace catalog/evidence/ledger e directory con junction per safe_rmtree."""
    ws = tmp_path / "cat_int_ws"
    shards_d = ws / ".staging" / "nk_genome" / "shards"
    shards_d.mkdir(parents=True)
    (ws / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"shards": {"DOM-03": {}}}), encoding="utf-8")
    (shards_d / "DOM-03.json").write_text(json.dumps({
        "domain": {"domain_id": "DOM-03", "name": "Build", "primary_skill": "NK-Builder", "keywords": ["build"]},
        "skills_index": {"NK-Builder": {"dashboard_node": 3, "native_subagent": "NK-Builder-Agent", "routing_keywords": ["code"]}},
    }), encoding="utf-8")
    sk_d = ws / ".agents" / "skills" / "NK-Builder"
    sk_d.mkdir(parents=True)
    (sk_d / "SKILL.md").write_text("---\ndashboard_node: 3\ndefault_mode: mode_b\n---\n", encoding="utf-8")
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    j_root, tgt_out = tmp_path / "rm_int_root", tmp_path / "out_keep"
    (j_root / "sub").mkdir(parents=True)
    tgt_out.mkdir()
    (tgt_out / "keep.txt").write_text("safe", encoding="utf-8")
    _mk_reparse_dir(j_root / "sub" / "junc", tgt_out)
    return tmp_path, ws, j_root, tgt_out


def test_c008_c079_platform_runner_utf8_subprocess_timeout_and_stdlib_s(tmp_path: Path) -> None:
    """[C-008][C-079] Copre import -S pure stdlib di paths, safe_subprocess_run UTF-8/timeout/404 e CLI --cmd."""
    from _internal.nk_common import paths as p

    pr = load_nk_script_module("platform_runner")
    scripts_dir = str(Path(p.__file__).resolve().parents[2])
    py_probe = "import _internal.nk_common.paths, sys; print('NK_UTF8_' + chr(0x00E8) + '_' + str(sys.stdout.encoding).lower())"
    rc_ok, out_ok, err_ok = pr.safe_subprocess_run(
        [sys.executable, "-S", "-c", py_probe], cwd=tmp_path, timeout=10.0, env={"PYTHONPATH": scripts_dir},
    )
    rc_to, _, err_to = pr.safe_subprocess_run([sys.executable, "-S", "-c", "import time; time.sleep(1)"], cwd=tmp_path, timeout=0.05)
    rc_nf, _, err_nf = pr.safe_subprocess_run(["__missing_w2db_bin__"], cwd=tmp_path)
    rc_cli, out_cli, _ = call_script_main_captured(pr, ["--cmd", f'"{sys.executable}" -S -c "print(42)"'])
    rc_empty, _, _ = call_script_main_captured(pr, [])

    assert (rc_ok, "NK_UTF8_\u00e8_utf-8" in out_ok, err_ok, rc_to, "[TIMEOUT]" in err_to) == (0, True, "", -1, True)
    assert (rc_nf, "[FILE_NOT_FOUND]" in err_nf, rc_cli, "42" in out_cli, rc_empty) == (127, True, 0, True, 2)
    with pytest.raises(ValueError):
        pr._tokenize_command_no_shell("python -c 'ok' && echo pwned")


def test_c008_c002_isolated_test_runner_nvme_mirror_overlay_and_grid_tier(
    isolated_runner_ws: Tuple[Path, Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-008][C-002] Copre run_detached_pytest su mirror NVMe con overlay, siblings e --grid-tier."""
    pr = load_nk_script_module("platform_runner")
    itr = load_script_by_relpath("isolated_test_runner", "scripts/_internal/nk_common/isolated_test_runner.py")
    tmp_path, mini_ws, parent, ws_s, tia_ws = isolated_runner_ws

    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    res = itr.run_detached_pytest(mini_ws, targets=("tests/test_sample.py",), extra_args=("-q", "--tb=line"), apply_overlay=True, log_dir=tmp_path / "diag", timeout_sec=20.0)
    monkeypatch.setattr(itr, "_is_sibling_projects_parent", lambda p: p == parent)
    m_dir = itr.mirror_workspace_to_nvme(ws_s, apply_overlay=False, mirror_siblings=True, overlay_siblings=True)
    try:
        sib_ok = ((m_dir / ".staging" / "scripts" / "s.py").is_file(), (m_dir.parent / "AppB" / "scripts" / "m.py").is_file())
    finally:
        itr.safe_rmtree(m_dir.parent)

    args_ok = SimpleNamespace(full_grid=False, grid_tier="T1", targets=None, changed=["scripts/vibe_sprint_router.py"], lane_id=None)
    targets_t1, plan = pr._resolve_grid_isolated_targets(args_ok, tia_ws, ("-q",))
    non_tmp_probe = Path("C:/Windows") if sys.platform == "win32" else Path("/usr")
    assert (itr.is_temp_workspace(tmp_path), itr.is_temp_workspace(non_tmp_probe), res["success"], res["passed"], res["failed"]) == (True, False, True, 1, 0)
    assert (res["mirror_cleaned"], itr.is_temp_workspace(Path(res["mirror_dir"])), sib_ok) == (True, True, (True, True))
    assert ("tests/test_g0_p0_fast.py" in targets_t1, "tests/test_g2_fast.py" in targets_t1, plan is not None) == (True, True, True)
    with pytest.raises(ValueError):
        pr._resolve_grid_isolated_targets(args_ok, tia_ws, ("-k", "foo"))


def test_c010_test_grid_selector_cli_tiers_and_caps(tmp_path: Path) -> None:
    """[C-010] Copre CLI platform_runner --grid-select (T1/T2/T3) e --check-grid-caps."""
    tgs = load_nk_script_module("platform_runner")
    caps_arg = str(_build_mini_caps_ws(tmp_path))

    rc1, out1, _ = call_script_main_captured(tgs, ["--grid-select", "--changed", "scripts/nk_session_bootstrap.py", "--tier", "T1", "--workspace-root", caps_arg, "--json"])
    rc2, out2, _ = call_script_main_captured(tgs, ["--grid-select", "--changed", "scripts/nk_session_bootstrap.py", "--tier", "T2", "--workspace-root", caps_arg, "--json"])
    rc3, out3, _ = call_script_main_captured(tgs, ["--grid-select", "--changed", "scripts/nk_session_bootstrap.py", "--tier", "T3", "--workspace-root", caps_arg, "--json"])
    rc_caps, out_caps, _ = call_script_main_captured(tgs, ["--check-grid-caps", "--workspace-root", caps_arg, "--json"])
    p1, p2, p3, caps = json.loads(out1), json.loads(out2), json.loads(out3), json.loads(out_caps)

    assert (rc1, p1["mode"], "G3" in p1["impacted_grids"]) == (0, "GRID_SELECTIVE", True)
    assert (rc2, "tests/test_g1_fast.py" in p2["target_test_files"]) == (0, True)
    assert (rc3, p3["mode"], "TIER_T3_CERTIFICATION" in p3["fail_closed_reasons"]) == (0, "FULL_GRID", True)
    assert (rc_caps, caps["passed"], caps["contracts_total"] >= 35) == (0, True, True)
    assert (5 <= caps["per_grid_counts"]["G0"] <= 150, 1 <= caps["p0_count"] <= 30) == (True, True)


def test_c008_c009_platform_runner_overlay_cli_and_cleanup_leases(
    overlay_cli_ws: Tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-008][C-009] Copre --overlay-staging reale su mirror NVMe, --cleanup-dev-servers leases/dry-run e fail CLI."""
    from _internal.nk_common import isolated_test_runner as itr

    pr = load_nk_script_module("platform_runner")
    tmp_path, ov_ws, mini_ws = overlay_cli_ws
    cmd_ov = f'"{sys.executable}" -S -c "print(__import__(\'scripts.ov_mod\',fromlist=[\'VAL\']).VAL)"'
    rc_ov, out_ov, _ = call_script_main_captured(pr, ["--overlay-staging", "--workspace-root", str(ov_ws), "--cmd", cmd_ov])
    rc_reg, out_reg, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_p", "--lease-op", "register", "--pid", str(os.getpid()), "--ports", "8124", "--json"])
    rc_lst, out_lst, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_p", "--lease-op", "list", "--json"])
    rc_rel, out_rel, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_p", "--lease-op", "release", "--json"])
    rc_dry, out_dry, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--ports", "65432", "--dry-run", "--json"])

    monkeypatch.setattr(itr, "run_detached_pytest", lambda **_k: {"status": "FAIL", "passed": 1, "failed": 1, "errors": 0, "skipped": 0, "deselected": 0, "duration_s": 0.2, "log_file": "f.log", "success": False, "exit_code": 1, "tail": "FAILED test_x"})
    args_iso = SimpleNamespace(workspace_root=str(mini_ws), pytest_args=None, full_grid=False, grid_tier="T1", changed=["pytest.ini"], targets=None, timeout=5.0, coverage=False, overlay_staging=False, lane_id=None, json=False)
    rc_fail = pr._run_pytest_isolated_cli(args_iso)

    assert (rc_ov, "staged" in out_ov, rc_reg, json.loads(out_reg)["lease"]["pid"] == os.getpid()) == (0, True, 0, True)
    assert (rc_lst, json.loads(out_lst)["count"] >= 1, rc_rel, json.loads(out_rel)["released_count"] >= 1) == (0, True, 0, True)
    assert (rc_dry, json.loads(out_dry)["dry_run"], rc_fail) == (0, True, 1)
    assert "FAILED test_x" in capsys.readouterr().out


def test_c005_c009_lane_registry_leases_and_dag_step_cli(
    lane_dag_ws: Tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-005][C-009] Copre run_tensor_lane_step, conflitti/wave preflight, stale parallel dir e TTL."""
    from _internal.nk_common import dag_wave_scheduler as pco_w, lane_leases as pco, lane_registry as lr
    from schemas import TaskDAGNode

    _tmp_p, repo, plan_f, stale_d = lane_dag_ws
    reg = pco.run_tensor_lane_step("lane-register", repo, "pco_l1", {"owner_cid": "cid_o", "base_repo_seq": 1, "declared_write_set": ["scripts/m_a.py"]})
    lst = pco.run_tensor_lane_step("lane-list", repo, None, {})
    auth = pco.run_tensor_lane_step("lane-authorize-child", repo, "pco_l1", {"owner_cid": "cid_o", "child_cid": "cid_c2"})
    clm = pco.run_tensor_lane_step("lane-claim", repo, "pco_l1", {"child_cid": "cid_c1"}, stdin_secret=reg["claim_secret"])
    ref = pco.run_tensor_lane_step("lane-claim", repo, "pco_l1", {"conv_id": "cid_o", "refresh": True})
    rel = pco.run_tensor_lane_step("lane-release", repo, "pco_l1", {"conv_id": "cid_o"})

    c_hard = pco_w.run_preflight_conflicts_or_waves("conflicts", repo, str(plan_f))
    c_sem = pco_w.run_preflight_conflicts_or_waves("conflicts", repo, None)
    node_pre = TaskDAGNode.create("t_pre", "edit", "NK-Builder-Agent", declared_write_set=["x.py"]).model_dump()
    w_res = pco_w.run_preflight_conflicts_or_waves("waves", repo, json.dumps({"nodes": [node_pre], "max_lanes": 2, "parent_lane_prefix": "g0"}))
    rm_ok = pco._locked_remove_stale_parallel_dir(stale_d, time.time() + 100.0, set(), set())

    clk = FakeClock(time.time())
    monkeypatch.setattr(lr.time, "time", clk)
    r_ttl = lr.register_lane(repo, "l_ttl_i", "cid_o", lease_ttl_sec=60.0)
    clk.advance(120.0)
    exp_acc = lr.verify_lane_access(repo, "l_ttl_i", "cid_o")
    lr.release_lane(repo, "l_ttl_i", None, force=True)

    assert (reg["status"], "claim_secret" in reg, lst["count"] >= 1, "cid_c2" in auth["record"]["authorized_cids"]) == ("OK", True, True, True)
    assert (clm["record"]["claimed_by"], ref["status"], rel["released"], c_hard["severity"]) == ("cid_c1", "OK", True, "HARD_CONFLICT")
    assert (c_sem["severity"], w_res["status"], w_res["total_tasks"], rm_ok) == ("SEMANTIC_COUPLED", "PASS", 1, True)
    assert (not stale_d.exists(), exp_acc) == (True, (False, "lane_expired"))
    for fn in (
        lambda: pco.run_tensor_lane_step("lane-register", repo, None, {}),
        lambda: pco.run_tensor_lane_step("lane-unknown", repo, "pco_l1", {}),
        lambda: pco_w.run_preflight_conflicts_or_waves("bad_mode", repo),
    ):
        with pytest.raises(ValueError):
            fn()


def test_c009_c071_commit_train_and_command_ledger_chain(tmp_path: Path) -> None:
    """[C-009][C-071] Copre commit_train_store seqlock/range/chain e command_ledger HMAC chain."""
    from _internal.nk_common import command_ledger as cl, commit_train_store as cts

    repo = tmp_path / "repo_cts_cl"
    repo.mkdir()
    key_b = cts._read_key_bytes(cts.ensure_commit_train_hmac_key())
    e1, _ = cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="M1", committed_files=["scripts/a.py"], deleted_files=["scripts/old.py"], staging_manifest_sha256="a" * 64)
    e1_rep, _ = cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="M1", committed_files=["scripts/a.py"], deleted_files=["scripts/old.py"], staging_manifest_sha256="a" * 64)
    sl1, sl2 = cts.set_commit_train_seqlock(repo, writing=True), cts.set_commit_train_seqlock(repo, writing=False)
    changed_cf, cf_map = cts.compute_changed_files_range(repo, 0, 1)
    _, head_p, hist_p = cts.resolve_commit_train_paths(repo.resolve())
    head_p.write_text(json.dumps({**_read_json(head_p), "seq": 99}), encoding="utf-8")
    ok_bad, _, errs_bad = cts.verify_commit_train_chain(repo)
    hist_p.unlink()

    cl_key = tmp_path / "cl_int.key"
    c1 = cl.append_ledger_entry(repo, conv_id="cid_i", tool_name="nk_preflight_status", lane_id="l1", key_path=cl_key)
    c2 = cl.append_ledger_entry(repo, conv_id="cid_i", tool_name="nk_verify_nvme", lane_id="l1", key_path=cl_key)
    cl_ok = cl.verify_command_ledger(repo, key_path=cl_key)
    led_p = cl.resolve_command_ledger_path(repo)
    lines = led_p.read_text(encoding="utf-8").splitlines()
    led_p.write_text("\n".join([lines[0], json.dumps({**json.loads(lines[1]), "tool_name": "forged"})]) + "\n", encoding="utf-8")
    cl_tamp = cl.verify_command_ledger(repo, key_path=cl_key)["valid"]
    ver_rep = cl.verify_report_payload("dast", cl.sign_report_payload("dast", {"passed": True}, repo, "a" * 64), repo, "a" * 64)

    assert (len(key_b) > 0, cts.has_commit_train_store(repo), e1["seq"], e1_rep["batch_id"]) == (True, True, 1, "b1")
    assert (sl1["seqlock_writing"], sl2["seqlock_writing"], "scripts/a.py" in changed_cf, cf_map["scripts/old.py"]) == (True, False, True, "scripts/old.py")
    assert (ok_bad, c1["seq"], c2["seq"]) == (False, 1, 2)
    assert (cl_ok["valid"], cl_tamp, ver_rep) == (True, False, (True, "ok"))
    with pytest.raises(ValueError, match="corrotta"):
        cts.append_commit_train_entry(repo, batch_id="b2", lane_id="l1", milestone="M2", committed_files=[], deleted_files=[], staging_manifest_sha256="b" * 64)


def test_c005_c072_c078_oracle_lock_grants_and_queue_flow(ol_sgs_ws: Tuple[Path, Path, Path, Path]) -> None:
    """[C-005][C-072][C-078] Copre oracle_lock manifest/EOL/escape, autonomous queue e session_grant_store."""
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs

    tmp_path, ol_dir, lock_p, repo = ol_sgs_ws
    ol.write_oracle_lock_manifest(lock_p, ol_dir, {"t.py": ol.compute_lf_sha256(ol_dir / "t.py"), "../sib.py": ol.compute_lf_sha256(ol_dir.parent / "sib.py")})
    v_ok = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    (ol_dir / "added.py").write_text("A = 1\n", encoding="utf-8")
    v_add = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    (ol_dir / "t.py").write_text("CHANGED\n", encoding="utf-8")
    v_mod = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    lock_p.write_text(json.dumps({"files": {"../../out.py": "a" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    v_esc = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    lock_p.write_text("{bad", encoding="utf-8")
    v_bad = ol.verify_oracle_lock_manifest(lock_p, ol_dir)

    kp, h64 = tmp_path / "q_sgs.key", "a" * 64
    ol.save_queue_state(repo, {"queue_id": "q1", "conv_id": "cid_q", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0}, key_path=kp)
    p_cmp = ol.pause_queue_compact(repo, key_path=kp)["status"]
    r_cmp = ol.resume_queue_compact(repo, key_path=kp)["status"]
    done = ol.advance_queue_lane(repo, "l1", "completed", increment_promotion=True, key_path=kp)
    fl = ol.flush_queue_sync(repo, key_path=kp)
    grant = sgs.issue_session_grant(repo, "cid_g", h64, h64, max_promotions=2, key_path=kp)
    ver = sgs.verify_session_grant(repo, "cid_g", key_path=kp)
    c1 = sgs.consume_grant_promotion(repo, "cid_g", grant["grant_id"], "b1", key_path=kp)
    rev = sgs.revoke_session_grant(repo, "cid_g", reason="done", key_path=kp)
    l0 = sgs.sign_l0_gate_record({"turn_prompt_sha256": h64}, repo, "cid_g", key_path=kp)

    assert (v_ok["passed"], "added:added.py" in v_add["mismatches"], "modified:t.py" in v_mod["mismatches"]) == (True, True, True)
    assert (any("escaped:" in m for m in v_esc["mismatches"]), v_bad["status"], p_cmp, r_cmp) == (True, "FAIL: oracle_lock corrupt", "PAUSED_COMPACT", "RUNNING")
    assert (done["status"], done["used_promotions"], fl, ver["valid"]) == ("COMPLETED", 1, True, True)
    assert (c1["remaining_promotions"], rev["revoked"], sgs.verify_l0_gate_record(l0, repo, "cid_g", key_path=kp)) == (1, True, True)
    with pytest.raises(ValueError, match="COMPLETED"):
        ol.advance_queue_lane(repo, "l1", "completed", key_path=kp)


def test_c006_c007_c071_catalog_evidence_and_ledger_runtime(catalog_runtime_ws: Tuple[Path, Path, Path, Path]) -> None:
    """[C-006][C-007][C-010][C-071] Copre integrazione catalog rehydrate, evidence cache, TaskLedger e safe_rmtree junction."""
    from _internal.nk_common import catalog as cat, ledger_runtime as lr, nvme_base_cache as nmh, tas_ssot_io as ec

    tgc = load_script_by_relpath("test_grid_contracts", "scripts/schemas/test_grid_contracts.py")
    tmp_path, ws, j_root, tgt_out = catalog_runtime_ws
    cat.clear_catalog_cache()
    try:
        man = cat.load_registry_manifest(ws, rehydrate=True)
        rules = cat.get_skill_routing_rules(ws)
        ok_c = cat.validate_catalog_contracts([{"name": "NK-T", "description": "Valid", "domain_id": "DOM-01"}], tgc.SkillFrontmatterContract)
    finally:
        cat.clear_catalog_cache()

    k1 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64)
    ec.write_cached_evidence(ws, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    ec_hit = ec.read_cached_evidence(ws, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)

    tl = lr.TaskLedger(tmp_path / "tl_int.jsonl")
    tl.add_task("t1", "build", "NK-Builder-Agent")
    tl.add_task("t2", "test", "NK-Builder-Agent", parent_ids=["t1"])
    pl = lr.ProgressLedger(tmp_path / "pl_int.jsonl")
    pl.append_event("e1", "t1", 0, "STARTED")
    rm_ok = nmh.safe_rmtree(j_root)

    assert ("NK-Builder" in man.get("skills_index", {}), len(rules), ok_c["passed"], ec_hit) == (True, 1, True, {"exit_code": 0, "success": True})
    assert (tl.verify_dag()[0], [n.task_id for n in tl.get_roots()], [n.task_id for n in tl.get_leaves()], len(pl.read_events("t1"))) == (True, ["t1"], ["t2"], 1)
    assert (rm_ok, not j_root.exists(), (tgt_out / "keep.txt").is_file()) == (True, True, True)


def _unlink_reparse_dir(link_path: Path) -> None:
    if sys.platform == "win32":
        os.rmdir(str(link_path))
    else:
        os.unlink(str(link_path))


def test_b2b_cov_json_out_atomic_and_reparse_guard(tmp_path: Path) -> None:
    """Verifica export atomico cov.json, confinamento TEMP/.json e blocco reparse su cov_json_out e mirror cleanup."""
    from _internal.nk_common import isolated_test_runner as itr

    src, dst = tmp_path / "cov_src.json", tmp_path / "out" / "cov.json"
    src.write_text('{"totals": {"num_statements": 1}}', encoding="utf-8")
    ok_exp = itr._atomic_export_cov_json(src, dst)
    miss_exp = itr._atomic_export_cov_json(tmp_path / "absent.json", dst)
    assert (ok_exp, miss_exp, _read_json(dst)) == (True, False, {"totals": {"num_statements": 1}})
    non_tmp_dir = Path("C:/Windows") if sys.platform == "win32" else Path("/usr")
    with pytest.raises(ValueError, match="TEMP"):
        itr._atomic_export_cov_json(src, non_tmp_dir / "evil.json")
    with pytest.raises(ValueError, match="TEMP"):
        itr._atomic_export_cov_json(src, tmp_path / "out" / "evil.py")
    normal_dir = tmp_path / "clean_mirror"
    normal_dir.mkdir()
    target_dir, junc_dir = tmp_path / "real_target", tmp_path / "junc_mirror"
    _mk_reparse_dir(junc_dir, target_dir)
    keep_f = target_dir / "keep.txt"
    keep_f.write_text("safe", encoding="utf-8")
    try:
        assert (itr._safe_cleanup_mirror_root(normal_dir), normal_dir.exists()) == (True, False)
        assert (itr._safe_cleanup_mirror_root(junc_dir), keep_f.is_file()) == (False, True)
        with pytest.raises(ValueError, match="Reparse"):
            itr._atomic_export_cov_json(src, junc_dir / "cov.json")
    finally:
        _unlink_reparse_dir(junc_dir)


def test_b2b_skip_mirror_temp_preview_cache_hygiene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica skip_mirror automatico su preview mirror TEMP e igiene cache diagnostica."""
    from _internal.nk_common import isolated_test_runner as itr
    from _internal import platform_runner as pr_int

    preview_ws = tmp_path / "nk_ap_preview_demo" / "repo"
    preview_ws.mkdir(parents=True)
    cov_out = tmp_path / "cov_out.json"
    opts_on = pr_int._resolve_preview_and_cov_opts(SimpleNamespace(cov_json_out=str(cov_out), skip_mirror=False), preview_ws, False, None)
    opts_ov = pr_int._resolve_preview_and_cov_opts(SimpleNamespace(cov_json_out=None, skip_mirror=False), preview_ws, True, None)
    assert (pr_int._is_preview_temp_mirror(preview_ws), pr_int._is_preview_temp_mirror(WORKSPACE_ROOT)) == (True, False)
    assert (opts_on[0] == cov_out, opts_on[1], opts_on[2], opts_ov) == (True, True, True, (None, False, False))
    assert (itr._resolve_diag_last_file(tmp_path, None, True), itr._resolve_diag_last_file(tmp_path, None, False)) == (None, tmp_path / "pytest_iso_last.json")
    assert itr._select_parallel_files_for_run(True, False, None, ["tests"], (), preview_ws, {}) == []
    non_tmp = Path("C:/Windows") if sys.platform == "win32" else Path("/usr")
    with pytest.raises(ValueError, match="skip_mirror"):
        itr._prepare_detached_mirror(non_tmp, None, False, None, True)
    sib_par, sib_dst = tmp_path / "sib_par", tmp_path / "sib_dst"
    (sib_par / "app_a").mkdir(parents=True)
    (sib_par / ".hidden").mkdir(parents=True)
    (sib_par / ".hidden" / "x.txt").write_text("no", encoding="utf-8")
    sib_dst.mkdir()
    monkeypatch.setattr(itr, "_is_sibling_projects_parent", lambda p: p == sib_par)
    itr._mirror_sibling_projects(sib_dst, sib_par / "app_a", False, False)
    seen_tk: list[Any] = []
    monkeypatch.setattr(itr.subprocess, "run", lambda cmd, **_kw: seen_tk.append(cmd))
    monkeypatch.setitem(sys.modules, "psutil", None)
    itr._kill_detached_tree(99999999)
    assert ((sib_dst / ".hidden").exists(), bool(seen_tk) == (sys.platform == "win32")) == (False, True)
