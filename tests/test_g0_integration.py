# -*- coding: utf-8 -*-
"""Test Grid G0 Integration L2 (C-008, C-010) con sottoprocessi reali e mirror NVMe."""

from __future__ import annotations

import ast
import json
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import (
    WORKSPACE_ROOT,
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g0]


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


def _build_mini_pytest_ws(base_dir: Path) -> Path:
    ws = base_dir / "mini_ws"
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / ".staging/tests").mkdir(parents=True, exist_ok=True)
    (ws / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
    (ws / "tests/__init__.py").write_text("", encoding="utf-8")
    (ws / "tests/test_sample.py").write_text(
        "def test_overlay_ver() -> None:\n    val = 'prod'\n    assert val == 'staged'\n",
        encoding="utf-8",
    )
    (ws / ".staging/tests/test_sample.py").write_text(
        "def test_overlay_ver() -> None:\n    val = 'staged'\n    assert val == 'staged'\n",
        encoding="utf-8",
    )
    return ws


def test_c008_platform_runner_utf8_subprocess_and_command_safety(tmp_path: Path) -> None:
    """Verifica C-008: safe_subprocess_run UTF-8, flag -u, blocco metacaratteri e timeout."""
    pr = load_nk_script_module("platform_runner")
    py_probe = "import sys; print('NK_UTF8_' + chr(0x00E8) + '_' + str(sys.stdout.encoding).lower())"
    rc, out, _ = pr.safe_subprocess_run([sys.executable, "-c", py_probe], cwd=tmp_path, timeout=15.0)
    assert rc == 0
    assert "NK_UTF8_\u00e8_utf-8" in out
    assert pr._normalize_python_command(["python", "a.py"]) == ["python", "-u", "a.py"]
    with pytest.raises(ValueError):
        pr._tokenize_command_no_shell("python -c 'ok' && echo pwned")
    rc_to, _, err_to = pr.safe_subprocess_run(
        [sys.executable, "-c", "import time; time.sleep(5)"], cwd=tmp_path, timeout=0.3
    )
    assert rc_to == -1
    assert "[TIMEOUT]" in err_to


def test_c008_isolated_test_runner_nvme_mirror_and_grid_tier(tmp_path: Path) -> None:
    """Verifica C-008: enforcement NVMe --pytest-isolated, overlay staging e --grid-tier."""
    pr = load_nk_script_module("platform_runner")
    itr = load_script_by_relpath("isolated_test_runner", "scripts/_internal/nk_common/isolated_test_runner.py")
    assert itr.is_temp_workspace(tmp_path) is True
    assert itr.is_temp_workspace(Path("C:/Windows")) is False
    mini_ws = _build_mini_pytest_ws(tmp_path)
    res = itr.run_detached_pytest(
        mini_ws, targets=("tests/test_sample.py",), apply_overlay=True, timeout_sec=30.0
    )
    assert res["success"] is True
    assert res["passed"] == 1
    assert res["failed"] == 0
    assert res["mirror_cleaned"] is True
    assert itr.is_temp_workspace(Path(res["mirror_dir"])) is True

    args_ok = SimpleNamespace(
        full_grid=False, grid_tier="T1", targets=None,
        changed=["scripts/vibe_sprint_router.py"], lane_id=None,
    )
    targets_t1, plan = pr._resolve_grid_isolated_targets(args_ok, WORKSPACE_ROOT, ("-q",))
    assert "tests/test_g0_p0_fast.py" in targets_t1
    assert "tests/test_g2_fast.py" in targets_t1
    assert plan is not None
    with pytest.raises(ValueError):
        pr._resolve_grid_isolated_targets(args_ok, WORKSPACE_ROOT, ("-k", "foo"))


def test_c010_test_grid_selector_cli_changed_tiers_and_caps() -> None:
    """Verifica C-010: CLI test_grid_selector.py per --changed, --tier T1/T2/T3 e --check-caps."""
    tgs = load_nk_script_module("test_grid_selector")
    ws_arg = str(WORKSPACE_ROOT)
    rc1, out1, _ = call_script_main_captured(
        tgs, ["--changed", "scripts/nk_session_bootstrap.py", "--tier", "T1", "--workspace-root", ws_arg, "--json"]
    )
    rc2, out2, _ = call_script_main_captured(
        tgs, ["--changed", "scripts/nk_session_bootstrap.py", "--tier", "T2", "--workspace-root", ws_arg, "--json"]
    )
    rc3, out3, _ = call_script_main_captured(
        tgs, ["--changed", "scripts/nk_session_bootstrap.py", "--tier", "T3", "--workspace-root", ws_arg, "--json"]
    )
    rc_caps, out_caps, _ = call_script_main_captured(
        tgs, ["--check-caps", "--workspace-root", ws_arg, "--json"]
    )
    p1 = json.loads(out1)
    p2 = json.loads(out2)
    p3 = json.loads(out3)
    caps = json.loads(out_caps)
    assert rc1 == 0
    assert p1["mode"] == "GRID_SELECTIVE"
    assert "G3" in p1["impacted_grids"]
    assert rc2 == 0
    assert "tests/test_g1_fast.py" in p2["target_test_files"]
    assert rc3 == 0
    assert p3["mode"] == "FULL_GRID"
    assert "TIER_T3_CERTIFICATION" in p3["fail_closed_reasons"]
    assert rc_caps in (0, 1)
    assert caps["contracts_total"] >= 35
    assert 10 <= caps["per_grid_counts"]["G0"] <= 150
    assert 1 <= caps["p0_count"] <= 30


@pytest.mark.integration
def test_c005_gt14_envelope_pack_and_write(tmp_path: Path) -> None:
    """[C-005] Copre build_gt14_evidence_pack shrink e write_gt14_two_tier_envelope."""
    from _internal.nk_common import gt14_envelope as ge

    wins = [{"file": f"f{i}.py", "line": i, "snippet": "a" * 300} for i in range(4)]
    taint = [{"rule": f"R{i}", "detail": "b" * 250} for i in range(12)]
    pack = ge.build_gt14_evidence_pack(
        sbfl_windows=wins, sast_taint_diff=taint,
        oracle_lock_state={"mismatches": list(range(10))}, extra_evidence={"big": "z" * 500}, max_bytes=900,
    )
    assert pack["truncated"] is True and "extra_evidence" not in pack
    assert len(pack["sast_taint_diff"]) < 12

    res = ge.write_gt14_two_tier_envelope(
        "PASS", 1, {"tests": 10}, ["ok"], diag_dir=tmp_path, run_id="run:01!", sbfl_windows=["raw"],
    )
    assert Path(res["evidence_pack_path"]).is_file()
    assert Path(res["exec_digest_path"]).is_file()


@pytest.mark.integration
def test_c007_ledger_runtime_task_dag_and_progress(tmp_path: Path) -> None:
    """[C-007] Copre TaskLedger add/list/verify/roots/leaves e ProgressLedger."""
    from _internal.nk_common import ledger_runtime as lr

    tl_path = tmp_path / "task_ledger.jsonl"
    tl = lr.TaskLedger(tl_path)
    t1 = tl.add_task("t1", "build", "NK-Builder-Agent")
    tl.add_task("t2", "test", "NK-Builder-Agent", parent_ids=["t1"])
    assert tl.verify_dag()[0] is True
    assert [n.task_id for n in tl.get_roots()] == ["t1"]
    assert [n.task_id for n in tl.get_leaves()] == ["t2"]
    assert len(tl.list_tasks()) == 2
    with pytest.raises(ValueError, match="Duplicate"):
        tl.add_task("t1", "dup", "NK-Builder-Agent")
    with pytest.raises(ValueError, match="does not exist"):
        tl.add_task("t3", "bad", "NK-Builder-Agent", parent_ids=["ghost"])

    pl = lr.ProgressLedger(tmp_path / "prog.jsonl")
    assert pl.read_events() == []
    pl.append_event("e1", t1.task_id, 0, "STARTED", {"k": 1})
    pl.append_event("e2", "t2", 1, "COMPLETED")
    assert len(pl.read_events("t1")) == 1
    assert len(pl.read_events()) == 2


@pytest.mark.integration
def test_c009_lane_registry_authorize_release_and_errors(tmp_path: Path) -> None:
    """[C-009] Copre authorize_lane_child, claim errors e release_lane ownership."""
    from _internal.nk_common import lane_registry as lr

    reg = lr.register_lane(tmp_path, "lr_ext", "cid_owner", base_repo_seq=0)
    auth_rec = lr.authorize_lane_child(tmp_path, "lr_ext", "cid_owner", "cid_helper")
    assert "cid_helper" in auth_rec["authorized_cids"]
    with pytest.raises(PermissionError, match="non valido"):
        lr.claim_lane(tmp_path, "lr_ext", "cid_child", "wrong_secret", parent_cid="cid_owner")
    lr.claim_lane(tmp_path, "lr_ext", "cid_child", reg["claim_secret"], parent_cid="cid_owner")
    with pytest.raises(PermissionError, match="consumato"):
        lr.claim_lane(tmp_path, "lr_ext", "cid_child2", reg["claim_secret"])
    with pytest.raises(PermissionError, match="estraneo"):
        lr.release_lane(tmp_path, "lr_ext", "cid_stranger")
    assert lr.release_lane(tmp_path, "lr_ext", None, force=True) is True



@pytest.mark.integration
def test_g0_pr_kill_tree_and_subprocess_timeout_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-008] Copre platform_runner _kill_process_tree_sync, use_shell e TimeoutExpired."""
    pr = load_nk_script_module("platform_runner")
    pr._kill_process_tree_sync(0)
    assert pr._normalize_python_command(123) == 123

    killed: list[str] = []

    class _FakeProc:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def children(self, recursive: bool = True) -> list[Any]:
            return [SimpleNamespace(kill=lambda: killed.append("child"))]

        def kill(self) -> None:
            killed.append("parent")

    monkeypatch.setattr("subprocess.run", lambda *_a, **_k: None)
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(Process=_FakeProc))
    pr._kill_process_tree_sync(999)
    assert killed == ["child", "parent"]

    class _TimeoutPopen:
        pid = 101
        returncode = None

        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        def communicate(self, timeout: Any = None) -> tuple[str, str]:
            if timeout == 0.2:
                import subprocess
                raise subprocess.TimeoutExpired(cmd="x", timeout=0.2, output=b"o", stderr=b"e")
            return "", ""

        def kill(self) -> None:
            pass

    monkeypatch.setattr("subprocess.Popen", _TimeoutPopen)
    monkeypatch.setattr(pr, "_kill_process_tree_sync", lambda _p: None)
    rc, out, err = pr.safe_subprocess_run(["python", "a.py"], timeout=0.2, use_shell=True)
    assert rc == -1 and out == "o" and "[TIMEOUT]" in err
    assert pr.safe_subprocess_run("echo\nbad", use_shell=True)[0] == 1


@pytest.mark.integration
def test_g0_pr_cli_main_cmd_and_overlay_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-008] Copre platform_runner.main con --pytest-isolated, senza --cmd, --cmd e --overlay-staging."""
    from _internal.nk_common import isolated_test_runner as itr
    pr = load_nk_script_module("platform_runner")

    monkeypatch.setattr(pr, "_run_pytest_isolated_cli", lambda _a: 0)
    assert call_script_main_captured(pr, ["--pytest-isolated"])[0] == 0

    assert call_script_main_captured(pr, [])[0] == 2

    monkeypatch.setattr(pr, "safe_subprocess_run", lambda **_k: (0, "plain_out", "plain_err"))
    rc1, out1, err1 = call_script_main_captured(pr, ["--cmd", "echo ok"])
    assert rc1 == 0 and "plain_out" in out1 and "plain_err" in err1

    mirror_root = tmp_path / "m_root"
    mirror_dir = mirror_root / "ws"
    mirror_dir.mkdir(parents=True)
    monkeypatch.setattr(itr, "mirror_workspace_to_nvme", lambda *_a, **_k: mirror_dir)
    monkeypatch.setattr(itr, "safe_rmtree", lambda _p: True)
    rc2, out2, _ = call_script_main_captured(pr, ["--overlay-staging", "--workspace-root", str(tmp_path), "--cmd", "echo ov"])
    assert rc2 == 0 and "plain_out" in out2


@pytest.mark.integration
def test_g0_pr_cli_isolated_text_failure_and_grid_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-008] Copre _run_pytest_isolated_cli failure tail e _resolve_grid_isolated_targets --grid-tier."""
    from _internal.nk_common import isolated_test_runner as itr
    pr = load_nk_script_module("platform_runner")

    mini_ws = _build_mini_tia_ws(tmp_path)
    targets, plan = pr._resolve_grid_isolated_targets(
        SimpleNamespace(full_grid=False, grid_tier="T1", changed=["pytest.ini"], lane_id=None, targets=None),
        mini_ws,
        ("-q",),
    )
    assert plan is not None and "tests/test_g0_p0_fast.py" in targets

    fail_res = {
        "status": "FAIL", "passed": 1, "failed": 1, "errors": 0, "skipped": 0,
        "deselected": 0, "duration_s": 0.2, "log_file": "f.log", "success": False,
        "exit_code": 1, "tail": "FAILED test_x",
    }
    monkeypatch.setattr(itr, "run_detached_pytest", lambda **_k: dict(fail_res))
    args = SimpleNamespace(workspace_root=str(mini_ws), pytest_args=None, full_grid=False, grid_tier="T1", changed=["pytest.ini"], targets=None, timeout=5.0, coverage=False, overlay_staging=False, lane_id=None, json=False)
    assert pr._run_pytest_isolated_cli(args) == 1
    assert "FAILED test_x" in capsys.readouterr().out


@pytest.mark.integration
def test_g0_itr_mirror_siblings_copy_staging_and_cleanup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-002] Copre isolated_test_runner _copy_staging_to_mirror, _mirror_sibling_projects e rollback."""
    from _internal.nk_common import isolated_test_runner as itr

    parent = tmp_path / "NK_Proget_Locale"
    ws = parent / "AppA"
    sib = parent / "AppB"
    for root in (ws, sib):
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
        (root / ".staging" / "scripts").mkdir(parents=True)
        (root / ".staging" / "scripts" / "s.py").write_text("S = 1\n", encoding="utf-8")

    monkeypatch.setattr(itr, "_is_sibling_projects_parent", lambda p: p == parent)
    m_dir = itr.mirror_workspace_to_nvme(ws, apply_overlay=False, mirror_siblings=True, overlay_siblings=True)
    try:
        assert (m_dir / ".staging" / "scripts" / "s.py").is_file()
        assert (m_dir.parent / "AppB" / "scripts" / "m.py").is_file()
    finally:
        itr.safe_rmtree(m_dir.parent)

    monkeypatch.setattr(itr, "_populate_mirror_workspace", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        itr.mirror_workspace_to_nvme(ws)


@pytest.mark.integration
def test_g0_itr_junit_flags_metrics_cov_and_detached_env(tmp_path: Path) -> None:
    """[C-002] Copre _resolve_junit_flag_path, _extract_pytest_metrics (cov JSON) e _prepare_detached_env."""
    from _internal.nk_common import isolated_test_runner as itr

    assert itr._resolve_junit_flag_path(["--junitxml=a.xml"], tmp_path / "d.xml") == ([], Path("a.xml"))
    assert itr._resolve_junit_flag_path(["--junitxml", "b.xml"], tmp_path / "d.xml") == ([], Path("b.xml"))
    assert itr._resolve_junit_flag_path(["-q"], tmp_path / "d.xml")[1] == tmp_path / "d.xml"

    cov_p = tmp_path / "cov.json"
    cov_p.write_text(json.dumps({"totals": {"num_statements": 10, "covered_lines": 8, "num_branches": 4, "covered_branches": 3, "percent_covered": 78.57}}), encoding="utf-8")
    m_ok = itr._extract_pytest_metrics("2 passed in 0.1s", cov_p)
    assert m_ok["coverage"]["statement_coverage_pct"] == 80.0 and m_ok["coverage"]["true_branch_coverage_pct"] == 75.0
    cov_p.write_text("{corrupt", encoding="utf-8")
    assert "coverage" not in itr._extract_pytest_metrics("1 passed in 0.1s", cov_p)

    m_dir = tmp_path / "m_ws"
    (m_dir / ".staging").mkdir(parents=True)
    env = itr._prepare_detached_env(m_dir, apply_overlay=False)
    assert str(m_dir / ".staging") in env["PYTHONPATH"]


@pytest.mark.integration
def test_g0_itr_prepare_mirror_skip_and_run_detached_inproc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-002] Copre _prepare_detached_mirror, _build_single_pytest_cmd e run_detached_pytest in-process."""
    from _internal.nk_common import isolated_test_runner as itr

    with pytest.raises(ValueError, match="skip_mirror"):
        itr._prepare_detached_mirror(Path("G:/Il mio Drive/Antigravity/NK_Hub"), None, False, None, skip_mirror=True)

    ws = tmp_path / "ws_iso"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir()
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")

    env_d: dict[str, str] = {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    cmd = itr._build_single_pytest_cmd(["tests/test_a.py"], tmp_path / "bt", [], ["-q"], True, tmp_path / "cov.json", tmp_path, ws, env_d)
    assert "-p" in cmd and "--cov-branch" in cmd

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setattr(itr, "should_use_parallel_shards", lambda *_a, **_k: [])
    monkeypatch.setattr(itr, "_run_single_detached_proc", lambda *_a, **_k: (0, False, 0.05, "1 passed in 0.05s"))
    res = itr.run_detached_pytest(ws, targets=["tests/test_a.py"], log_dir=tmp_path / "diag", skip_mirror=True)
    assert res["status"] == "PASS" and res["passed"] == 1 and res["mirror_cleaned"] is True


@pytest.mark.integration
def test_g0_pco_run_tensor_lane_step_all_subcommands(tmp_path: Path) -> None:
    """[C-005] Copre parallel_cli_ops run_tensor_lane_step su tutti i subcomandi e validation errors."""
    from _internal.nk_common import parallel_cli_ops as pco

    with pytest.raises(ValueError, match="lane_id obbligatorio"):
        pco.run_tensor_lane_step("lane-register", tmp_path, None, {})
    with pytest.raises(ValueError, match="booleano"):
        pco.run_tensor_lane_step("lane-register", tmp_path, "pco_l1", {"base_repo_seq": True, "owner_cid": "cid_o"})

    reg = pco.run_tensor_lane_step("lane-register", tmp_path, "pco_l1", {"owner_cid": "cid_o", "base_repo_seq": 1})
    assert reg["status"] == "OK" and "claim_secret" in reg
    lst = pco.run_tensor_lane_step("lane-list", tmp_path, None, {})
    assert lst["count"] >= 1
    auth = pco.run_tensor_lane_step("lane-authorize-child", tmp_path, "pco_l1", {"owner_cid": "cid_o", "child_cid": "cid_c2"})
    assert "cid_c2" in auth["record"]["authorized_cids"]
    clm = pco.run_tensor_lane_step("lane-claim", tmp_path, "pco_l1", {"child_cid": "cid_c1"}, stdin_secret=reg["claim_secret"])
    assert clm["record"]["claimed_by"] == "cid_c1"
    ref = pco.run_tensor_lane_step("lane-claim", tmp_path, "pco_l1", {"conv_id": "cid_o", "refresh": True})
    assert ref["status"] == "OK"
    rel = pco.run_tensor_lane_step("lane-release", tmp_path, "pco_l1", {"conv_id": "cid_o"})
    assert rel["released"] is True
    with pytest.raises(ValueError, match="non supportato"):
        pco.run_tensor_lane_step("lane-unknown", tmp_path, "pco_l1", {})


@pytest.mark.integration
def test_g0_pco_preflight_conflicts_and_waves_modes(tmp_path: Path) -> None:
    """[C-005] Copre parallel_cli_ops _load_plans_payload e run_preflight_conflicts_or_waves."""
    from _internal.nk_common import parallel_cli_ops as pco

    assert pco._load_plans_payload("  ", tmp_path) is None
    plan_f = tmp_path / "plans.json"
    plan_f.write_text(json.dumps({"l1": ["scripts/a.py"], "l2": ["scripts/a.py"]}), encoding="utf-8")
    c_ov = pco.run_preflight_conflicts_or_waves("conflicts", tmp_path, "plans.json")
    assert c_ov["status"] == "FAIL" and c_ov["severity"] == "HARD_CONFLICT"

    c_cand = pco.run_preflight_conflicts_or_waves("conflicts", tmp_path, json.dumps({"candidate_write_set": ["x.py"]}))
    assert c_cand["status"] == "PASS"
    c_list = pco.run_preflight_conflicts_or_waves("conflicts", tmp_path, json.dumps(["x.py"]))
    assert c_list["status"] == "PASS"
    assert pco._scan_lane_map_conflicts(tmp_path, {}, lambda _r, _w: SimpleNamespace(model_dump=lambda: {"severity": "DISJOINT"}))["status"] == "PASS"

    w_res = pco.run_preflight_conflicts_or_waves("waves", tmp_path, json.dumps({"tasks": [{"task_id": "t1", "declared_write_set": ["a.py"]}], "max_lanes": 2}))
    assert w_res["status"] == "PASS" and w_res["total_tasks"] == 1
    assert pco.run_preflight_conflicts_or_waves("waves", tmp_path, None)["status"] == "PASS"
    with pytest.raises(ValueError, match="non valida"):
        pco.run_preflight_conflicts_or_waves("bad_mode", tmp_path)


@pytest.mark.integration
def test_g0_pco_queue_item_active_and_locked_remove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-005] Copre _is_queue_item_active, _has_active_queue_item e _locked_remove_stale_parallel_dir."""
    from _internal.nk_common import parallel_cli_ops as pco

    assert pco._is_queue_item_active("not_dict", set()) is False
    assert pco._is_queue_item_active({"pid": 0}, set()) is False
    assert pco._is_queue_item_active({"pid": True}, set()) is True
    assert pco._is_queue_item_active({"pid": "bad"}, set()) is True
    assert pco._is_queue_item_active({"pid": 42}, {42}) is True

    qp = tmp_path / "q.json"
    qp.write_text(json.dumps({"items": [{"pid": 42}]}), encoding="utf-8")
    assert pco._has_active_queue_item(qp, {42}) is True

    stale_d = tmp_path / "stale_par"
    stale_d.mkdir()
    monkeypatch.setattr(pco.tempfile, "gettempdir", lambda: str(tmp_path))
    assert pco._locked_remove_stale_parallel_dir(stale_d, time.time() + 100.0, set(), set()) is True
    assert not stale_d.exists()


@pytest.mark.integration
def test_g0_cr_frontmatter_scalars_cache_and_errors(tmp_path: Path) -> None:
    """[C-006] Copre catalog_routing _parse_frontmatter_scalar e _read_skill_frontmatter_cached."""
    from _internal.nk_common import catalog_routing as cr

    assert cr._parse_frontmatter_scalar("  ") == ""
    assert cr._parse_frontmatter_scalar("'abc'") == "abc"
    assert cr._parse_frontmatter_scalar("true") is True and cr._parse_frontmatter_scalar("FALSE") is False
    assert cr._parse_frontmatter_scalar("42") == 42 and cr._parse_frontmatter_scalar("[1, 2]") == [1, 2]
    assert cr._read_skill_frontmatter_cached(tmp_path / "missing.md") == {}

    no_fm = tmp_path / "nofm.md"
    no_fm.write_text("# No frontmatter", encoding="utf-8")
    assert cr._read_skill_frontmatter_cached(no_fm) == {}
    unclosed = tmp_path / "unclosed.md"
    unclosed.write_text("---\nname: x\n", encoding="utf-8")
    assert cr._read_skill_frontmatter_cached(unclosed) == {}

    sk = tmp_path / "SKILL.md"
    sk.write_text("---\n# comment\nname: 'NK-S'\ntags:\n  - alpha\n  - 7\n---\nBody\n", encoding="utf-8")
    fm1 = cr._read_skill_frontmatter_cached(sk)
    fm2 = cr._read_skill_frontmatter_cached(sk)
    assert fm1 == {"name": "NK-S", "tags": ["alpha", 7]} and fm1 == fm2


@pytest.mark.integration
def test_g0_cr_dashboard_node_map_mode_map_and_counts(tmp_path: Path) -> None:
    """[C-006] Copre get_dashboard_node_map, get_skill_mode_map e get_catalog_counts."""
    from _internal.nk_common import catalog_routing as cr

    ws = tmp_path / "cr_ws"
    for name, body in (
        ("SkHub", '---\ndashboard_node: "Hub"\ndefault_mode: mode_a\n---\n'),
        ("SkBad", '---\ndashboard_node: "not_int"\nread_only: true\n---\n'),
        ("SkTwo", '---\ndashboard_node: "2"\ndomain_id: "DOM-03"\nnative_subagent: "NK-Builder-Agent"\ndefault_mode: mode_b\n---\n'),
    ):
        d = ws / ".agents" / "skills" / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(body, encoding="utf-8")
    (ws / ".agents" / "agents" / "Ag1").mkdir(parents=True)
    (ws / ".agents" / "agents" / "Ag1" / "agent.md").write_text("name: Ag1\n", encoding="utf-8")

    nodes = cr.get_dashboard_node_map(ws)
    assert list(nodes.keys()) == [2] and nodes[2][0] == "SkTwo"
    modes = cr.get_skill_mode_map(ws)
    assert modes["SkHub"] == "mode_a" and modes["SkBad"] == "mode_d" and modes["SkTwo"] == "mode_b"
    counts = cr.get_catalog_counts(ws)
    assert (counts["skills"], counts["agents"], counts["dashboard_nodes"]) == (3, 1, 1)


@pytest.mark.integration
def test_g0_cr_validate_catalog_contracts_pass_and_fail() -> None:
    """[C-006] Copre validate_catalog_contracts con model_cls None, valido e non valido."""
    from _internal.nk_common import catalog_routing as cr
    cat = load_script_by_relpath("nk_catalog_contracts", "scripts/schemas/nk_catalog_contracts.py")

    assert cr.validate_catalog_contracts([{"x": 1}], None) == {"passed": True, "errors": [], "validated": 1}
    ok = cr.validate_catalog_contracts([{"name": "NK-Test", "description": "Valid", "domain_id": "DOM-01"}], cat.SkillFrontmatterContract)
    assert ok["passed"] is True and ok["errors"] == []
    bad = cr.validate_catalog_contracts([{"name": "NK-Test", "description": "Bad", "domain_id": "DOM-99"}], cat.SkillFrontmatterContract)
    assert bad["passed"] is False and len(bad["errors"]) == 1


@pytest.mark.integration
def test_g0_nsg_local_appdata_drive_probe_and_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-006] Copre nvme_storage_guards resolve_local_appdata_dir, _win32_drive_is_cloud e _finalize."""
    from _internal.nk_common import nvme_storage_guards as nsg

    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    la = tmp_path / "la_dir"
    la.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(la))
    assert nsg.resolve_local_appdata_dir() == la.resolve()

    monkeypatch.setenv("LOCALAPPDATA", "G:/Il mio Drive/fake")
    monkeypatch.setattr(nsg.tempfile, "gettempdir", lambda: str(tmp_path))
    assert nsg.resolve_local_appdata_dir() == tmp_path.resolve()

    nsg._DRIVE_CLOUD_CACHE.pop("Z:\\", None)
    monkeypatch.setattr(nsg, "_probe_win32_drive_cloud", lambda _d: (_ for _ in ()).throw(OSError("no drive")))
    assert nsg._win32_drive_is_cloud("Z:\\") is False
    monkeypatch.setattr(nsg.sys, "platform", "linux")
    assert nsg._win32_drive_is_cloud("Z:\\") is False

    target = tmp_path / "no_create_dir"
    assert nsg._finalize_nvme_target_dir(target, create_dir=False) == target


@pytest.mark.integration
def test_g0_nsg_posix_lock_timeout_and_win32_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-001] Copre FailClosedNamedMutex timeout POSIX, contesa e errori Win32."""
    from _internal.nk_common import nvme_storage_guards as nsg

    monkeypatch.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "timeout"))
    with pytest.raises(TimeoutError):
        nsg.FailClosedNamedMutex("Local\\NK_T_Timeout", wait_ms=0).acquire()

    monkeypatch.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "access_denied"))
    with pytest.raises(OSError, match="access_denied"):
        nsg.FailClosedNamedMutex("Local\\NK_T_Err", wait_ms=0).acquire()

    monkeypatch.setattr(nsg.sys, "platform", "linux")
    monkeypatch.setattr(nsg.tempfile, "gettempdir", lambda: str(tmp_path))
    m = nsg.FailClosedNamedMutex("Local\\NK_T_Posix_TO", wait_ms=0)
    monkeypatch.setattr(m, "_try_open_posix_lock", lambda *_a, **_k: (_ for _ in ()).throw(OSError("busy")))
    with pytest.raises(TimeoutError):
        m.acquire()


@pytest.mark.integration
def test_g0_ae_module_stmts_lazy_entries_and_dotted_edge_cases(tmp_path: Path) -> None:
    """[C-001] Copre ast_exports _iter_module_level_statements, _parse_lazy_export_entry e dotted edge cases."""
    from _internal.nk_common import ast_exports as ae

    src = (
        "try:\n    X = 1\nexcept Exception:\n    Y = 2\n"
        "with open('x') as f:\n    Z = 3\n"
        "_LAZY_EXPORT_MAP = {'Plain': '_internal.m', 123: 'bad', '': 'empty', 'BadTup': (1, 2)}\n"
    )
    tree = ast.parse(src)
    assert len(ae._iter_module_level_statements(tree)) >= 5
    assert ae.extract_lazy_export_specs(tree) == {"Plain": ("_internal.m", "Plain")}

    pkg = tmp_path / "scripts" / "mypkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    assert ae.resolve_dotted_module_file(".sub", [tmp_path / "scripts"], cur_dir=None) is None
    assert ae.resolve_dotted_module_file(".sub", [tmp_path / "other"], cur_dir=pkg) is None
    assert ae.resolve_dotted_module_file(".", [tmp_path / "scripts"], cur_dir=tmp_path / "scripts", alias_name="mypkg") == (pkg / "__init__.py").resolve()
    assert ae.resolve_dotted_module_file("", [tmp_path / "scripts"]) is None


@pytest.mark.integration
def test_g0_ae_search_roots_cache_and_lazy_reexports(tmp_path: Path) -> None:
    """[C-001] Copre resolve_scripts_search_roots fallback, memo/cache hit e _LAZY_EXPORT_MAP re-export."""
    from _internal.nk_common import ast_exports as ae

    plain_f = tmp_path / "plain_dir" / "mod.py"
    plain_f.parent.mkdir(parents=True)
    plain_f.write_text("class Plain:\n    pass\n", encoding="utf-8")
    assert ae.resolve_scripts_search_roots(plain_f) == [plain_f.parent]

    sc = tmp_path / "repo" / "scripts"
    (sc / "_internal" / "p").mkdir(parents=True)
    sub = sc / "_internal" / "p" / "sub.py"
    sub.write_text("class SubCls:\n    pass\n" + ("# pad\n" * 5), encoding="utf-8")
    bad = sc / "_internal" / "p" / "bad.py"
    bad.write_text("def (\n", encoding="utf-8")
    fac = sc / "fac.py"
    fac.write_text(
        "from _internal.p.bad import X\n"
        "_LAZY_EXPORT_MAP = {'SubAlias': ('_internal.p.sub', 'SubCls'), 'Ext': 'json:loads'}\n",
        encoding="utf-8",
    )
    memo: dict[Path, set[str]] = {}
    assert ae.collect_exported_class_names(ast.parse(fac.read_text(encoding="utf-8")), fac, _memo=memo) == ["SubAlias"]
    assert ae.collect_exported_class_names(ast.parse(fac.read_text(encoding="utf-8")), fac, _memo=memo) == ["SubAlias"]


@pytest.mark.integration
def test_g0_lr_validation_refresh_token_and_prune_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-005] Copre lane_registry validazioni, refresh token/auth, verify_lane_access e prune."""
    from _internal.nk_common import lane_registry as lr

    assert lr.is_valid_owner_cid(123) is False
    assert lr.is_valid_owner_cid("default_1") is False
    monkeypatch.setenv("NK_PARALLEL_DIR", "  ")
    with pytest.raises(ValueError, match="NK_PARALLEL_DIR"):
        lr._parallel_root()
    monkeypatch.delenv("NK_PARALLEL_DIR", raising=False)

    with pytest.raises(ValueError, match="claim_ttl_sec"):
        lr._validate_claim_ttl(True)
    with pytest.raises(ValueError, match="base_repo_seq"):
        lr._resolve_base_repo_seq(tmp_path, -2)

    assert lr.verify_lane_access(tmp_path, "bad lane!", "cid_1") == (False, "invalid_lane_id")
    assert lr.verify_lane_access(tmp_path, "ok_l1", "auto") == (False, "invalid_or_default_cid")
    assert lr.verify_lane_access(tmp_path, "ok_l1", "cid_1") == (False, "lane_not_registered")

    reg = lr.register_lane(tmp_path, "ok_l1", "cid_o", base_repo_seq=0)
    with pytest.raises(ValueError, match="vuoto"):
        lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_o", claim_token="  ")
    with pytest.raises(PermissionError, match="non valido"):
        lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_o", claim_token="wrong")
    assert lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_o", claim_token=reg["claim_secret"])["last_heartbeat_by"] == "cid_o"

    lr.claim_lane(tmp_path, "ok_l1", "cid_c", reg["claim_secret"])
    with pytest.raises(PermissionError, match="non verificabile"):
        lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_stranger", claim_token="any")
    assert lr.release_lane(tmp_path, "ok_l1", "cid_o") is True
    assert lr.release_lane(tmp_path, "ok_l1", "cid_o") is False
