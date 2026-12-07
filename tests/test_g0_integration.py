# -*- coding: utf-8 -*-
"""Test Grid G0 Integration L2 (C-008, C-010, C-079) con sottoprocessi reali e mirror NVMe."""

from __future__ import annotations

import ast
import json
import os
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


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


def _exercise_platform_runner_pure_branches(pr: Any) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("subprocess.Popen", lambda *_a, **_k: _raise_exc(FileNotFoundError, "no bin"))
        rc_404 = pr.safe_subprocess_run(["nk_no_such_bin_999"])[0]
    got_norm = (
        pr._normalize_python_command("pytest -q").endswith("-u -m pytest -q"),
        pr._normalize_python_command(["pytest", "-k", "a"])[:4] == [sys.executable, "-u", "-m", "pytest"],
        pr._tokenize_command_no_shell('echo "a\\"b" c') == ["echo", 'a"b', "c"],
        pr._decode_stream_output(b"xy"),
        pr._decode_stream_output(None),
        pr._build_subprocess_env({"K": "V"}, True)["K"],
        rc_404,
    )
    assert got_norm == (True, True, True, "xy", "", "V", 127)
    for bad_tok in ("a\x00b", "a & b", "echo $(id)", '"unclosed'):
        with pytest.raises(ValueError):
            pr._tokenize_command_no_shell(bad_tok)
    for bad_argv in ("", ["a\nb"], ["run.bat", "x\x00y"], ["run.bat", "a&b"]):
        with pytest.raises(ValueError):
            pr._prepare_argv_no_shell(bad_argv, {})
    with pytest.raises(ValueError, match="-k/--deselect"):
        pr._resolve_grid_isolated_targets(SimpleNamespace(full_grid=True, grid_tier=None), Path("."), ("-k", "foo"))


def _exercise_nsg_error_and_posix_branches(tmp_path: Path) -> None:
    from _internal.nk_common import nvme_storage_guards as nsg

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nsg, "_get_shell32", lambda: SimpleNamespace(SHGetFolderPathW=lambda *_a: 1))
        shell_none = nsg._win32_shell_local_appdata()
        mp.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda _d: 4, GetVolumeInformationW=lambda *_a: 0))
        remote_cloud = nsg._probe_win32_drive_cloud("Z:\\")
        def _vol_cb(_d: Any, v: Any, *_a: Any) -> int:
            v.value = "GoogleDrive"
            return 1
        mp.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda _d: 3, GetVolumeInformationW=_vol_cb))
        got_cloud = (shell_none, remote_cloud, nsg._probe_win32_drive_cloud("G:\\"), nsg.is_cloud_mount_path(""), nsg.is_cloud_mount_path("C:/onedrive - x/f"))
        mp.setattr(nsg.sys, "platform", "linux")
        mp.setattr(nsg, "_fcntl", None)
        mtx = nsg.FailClosedNamedMutex("g0_topoff_posix", wait_ms=0)
        mtx.acquire()
        mtx.acquire()
        depth_2 = mtx._posix_depth
        mtx.release()
        mtx.release()
        mtx.release()
        assert (got_cloud, depth_2) == ((None, True, True, False, True), 2)
        lp = nsg._prepare_posix_lock_path("g0_topoff_to")
        nsg._POSIX_LOCKS[lp] = (-1, -1, 1)
        with pytest.raises(TimeoutError):
            nsg.FailClosedNamedMutex("g0_topoff_to", wait_ms=0).acquire()
        nsg._POSIX_LOCKS.pop(lp, None)
        mp.setattr(nsg, "is_reparse_entry", lambda _p: True)
        with pytest.raises(OSError, match="Reparse"):
            nsg.ensure_nvme_local_dir(tmp_path / "r_dir", "fb", create_dir=False)
        mp.setattr(nsg.sys, "platform", "win32")
        mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "timeout"))
        with pytest.raises(TimeoutError):
            nsg.FailClosedNamedMutex("g0_w32_to").acquire()
        mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "denied"))
        with pytest.raises(OSError, match="denied"):
            nsg.FailClosedNamedMutex("g0_w32_err").acquire()


def _exercise_ipc_contracts_branches() -> None:
    from schemas import nk_ipc_contracts as ipc

    och = ipc.OchiaiDiagnosticPayload(top_fault="f.py:1", ochiai_score=0.5, spectrum_tuple=[1, 0, 1, 2], top_candidates=[["a", 0.5]])
    duck_def = type("RSIDefectVector", (), {"model_dump": lambda _s: {"tests_total": 2}})()
    duck_rec = type("RSIIterationRecord", (), {"model_dump": lambda _s: {"iteration": 2}})()
    rec = ipc.RSIIterationRecord(iteration=0, defects=duck_def)
    rep = ipc.RSISessionReport(session_id="S1", history=[rec, {"iteration": 1}, duck_rec])
    got = (
        och.estimate_token_count() > 0,
        ipc.OchiaiDiagnosticPayload._coerce_spectrum_tuple("x"),
        ipc.OchiaiDiagnosticPayload._coerce_top_candidates("y"),
        ipc.RSIDefectVector(tests_total=4, tests_passed=3).effective_totals(),
        ipc.RSIDefectVector(tests_total=0, tests_passed=2, tests_failed=1).effective_totals(),
        ipc.RSIDefectVector().effective_totals(),
        len(rep.history),
        "session_id" in rec.to_hash_payload(),
        ipc.RSISessionReport._validate_history("raw"),
        ipc.RSIIterationRecord._validate_defects(9),
    )
    assert got == (True, "x", "y", (3, 4), (2, 3), (0, 0), 3, True, "raw", 9)


def _exercise_ast_exports_and_grid_tia_branches(tmp_path: Path) -> None:
    from _internal.nk_common import ast_exports as ae, grid_tia as gt

    src = "if TYPE_CHECKING:\n    import a\nif t.TYPE_CHECKING:\n    import b\ntry:\n    import c\nexcept Exception:\n    pass\nelse:\n    pass\nfinally:\n    pass\nwith ctx:\n    pass\n_LAZY_EXPORT_MAP: dict = {' ': 'm', 1: 'm', 'A': 'mod:', 'B': ['m2', ' '], 'C': 9}\n"
    tree = ast.parse(src)
    assert len(ae._iter_module_level_statements(tree)) >= 5 and ae.extract_lazy_export_specs(tree) == {"A": ("mod", "A"), "B": ("m2", "B")}
    pkg_dir = tmp_path / ".staging" / "scripts" / "pkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("from .sub import SubCls\nfrom . import star_m\nclass RootCls:\n    pass\n", encoding="utf-8")
    (pkg_dir / "sub.py").write_text("def broken(:\n", encoding="utf-8")
    (pkg_dir / "star_m.py").write_text("class _Priv:\n    pass\nclass PubCls:\n    pass\n", encoding="utf-8")
    roots = ae.resolve_scripts_search_roots(tmp_path / ".staging" / "scripts" / "pkg" / "__init__.py")
    assert ae.resolve_dotted_module_file("scripts.pkg", roots) == (pkg_dir / "__init__.py").resolve()
    assert ae.resolve_dotted_module_file(".x", roots, cur_dir=None) is None and ae.resolve_dotted_module_file("...x", roots, cur_dir=pkg_dir) is None
    assert "RootCls" in ae.collect_exported_class_names(ast.parse((pkg_dir / "__init__.py").read_text(encoding="utf-8")), pkg_dir / "__init__.py", search_roots=roots)

    with pytest.raises(FileNotFoundError):
        gt.load_grid_manifest(tmp_path / "no_ws")
    m_ws = _build_mini_tia_ws(tmp_path / "tia_ext")
    (m_ws / "scripts" / "unmapped_xyz.py").write_text("import _no_such\n", encoding="utf-8")
    (m_ws / "scripts" / "bad_ast.py").write_text("def (\n", encoding="utf-8")
    plan_empty = gt.select_grid_targets(m_ws, [], tier="T1")
    plan_t3 = gt.select_grid_targets(m_ws, ["scripts/unmapped_xyz.py"], tier="T3", include_stress=True)
    assert ("NO_CHANGED_FILES_FULL_GRID" in plan_empty.fail_closed_reasons, "TIER_T3_CERTIFICATION" in plan_t3.fail_closed_reasons, "AST_PARSE_ERROR_FAIL_CLOSED" in plan_t3.fail_closed_reasons) == (True, True, True)


def _exercise_checker_branches(ws: Path, chk: Any) -> None:
    from _internal.preflight_health_check import checker as phc

    assert phc.PreflightHealthChecker().workspace_root.is_dir()
    sub_r = chk.reports_dir / "sub"
    sub_r.mkdir(parents=True, exist_ok=True)
    (sub_r / "TAS_Report_20260101.md").write_text("t", encoding="utf-8")
    (sub_r / "DAST_Report_1.json").write_text("{}", encoding="utf-8")
    (sub_r / ".hidden.md").write_text("h", encoding="utf-8")
    (chk.reports_dir / "foo_12345678-1234-1234-1234-123456789abc.md").write_text("u", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(phc.Path, "mkdir", lambda *_a, **_k: _raise_exc(OSError, "ro"))
        chk._ensure_autofix_dirs()
        mp.setattr(chk, "_check_ssot_anchor", lambda _af: {"passed": False, "details": "str_err"})
        mp.setattr(chk, "_check_baseline_alignment", lambda: {"passed": False, "details": "base_err"})
        mp.setattr(chk, "_check_ssot_governance", lambda: {"passed": False, "details": "gov_err"})
        res_fail = chk.run_full_check(auto_fix=False)
    assert (res_fail["status"], len(chk._collect_report_files_shallow()) >= 3, len(res_fail["issues_detected"]) >= 3) == ("FAIL", True, True)
    chk._check_report_retention(auto_fix=True, max_per_target=1)
    assert phc.PreflightHealthChecker(workspace_root=ws / "no_tr")._collect_tracking_bak_files_shallow() == []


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

    tia_ws = _build_mini_tia_ws(tmp_path / "tia_iso")
    (tia_ws / "scripts" / "vibe_sprint_router.py").write_text('"""stub."""\n', encoding="utf-8")
    args_ok = SimpleNamespace(
        full_grid=False, grid_tier="T1", targets=None,
        changed=["scripts/vibe_sprint_router.py"], lane_id=None,
    )
    targets_t1, plan = pr._resolve_grid_isolated_targets(args_ok, tia_ws, ("-q",))
    assert "tests/test_g0_p0_fast.py" in targets_t1
    assert "tests/test_g2_fast.py" in targets_t1
    assert plan is not None
    with pytest.raises(ValueError):
        pr._resolve_grid_isolated_targets(args_ok, tia_ws, ("-k", "foo"))


def test_c010_test_grid_selector_cli_changed_tiers_and_caps(tmp_path: Path) -> None:
    """Verifica C-010: CLI test_grid_selector.py per --changed, --tier T1/T2/T3 e --check-caps."""
    tgs = load_nk_script_module("test_grid_selector")
    mini_arg = str(_build_mini_tia_ws(tmp_path))
    ws_arg = str(WORKSPACE_ROOT)
    rc1, out1, _ = call_script_main_captured(
        tgs, ["--changed", "scripts/nk_session_bootstrap.py", "--tier", "T1", "--workspace-root", mini_arg, "--json"]
    )
    rc2, out2, _ = call_script_main_captured(
        tgs, ["--changed", "scripts/nk_session_bootstrap.py", "--tier", "T2", "--workspace-root", mini_arg, "--json"]
    )
    rc3, out3, _ = call_script_main_captured(
        tgs, ["--changed", "scripts/nk_session_bootstrap.py", "--tier", "T3", "--workspace-root", mini_arg, "--json"]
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
def test_c007_ledger_runtime_task_dag_progress_and_tamper(tmp_path: Path) -> None:
    """[C-007] Copre TaskLedger add/list/verify/roots/leaves, tamper detection e ProgressLedger."""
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
    assert (len(pl.read_events("t1")), len(pl.read_events())) == (1, 2)

    tamper_p = tmp_path / "tamper_ledger.jsonl"
    lr.TaskLedger(tamper_p).add_task("t1", "build", "NK-Builder-Agent")
    rec = json.loads(tamper_p.read_text(encoding="utf-8").strip())
    rec["action"] = "tampered"
    tamper_p.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity violation"):
        lr.TaskLedger(tamper_p)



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
    _exercise_platform_runner_pure_branches(pr)
    assert rc == -1 and out == "o" and "[TIMEOUT]" in err
    assert pr.safe_subprocess_run("echo\nbad", use_shell=True)[0] == 1


@pytest.mark.integration
def test_g0_pr_cli_cmd_overlay_and_isolated_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-008] Copre platform_runner.main con --pytest-isolated, --cmd, --overlay-staging e grid plan failure."""
    from _internal.nk_common import isolated_test_runner as itr
    pr = load_nk_script_module("platform_runner")

    with monkeypatch.context() as mp:
        mp.setattr(pr, "_run_pytest_isolated_cli", lambda _a: 0)
        assert call_script_main_captured(pr, ["--pytest-isolated"])[0] == 0
    assert call_script_main_captured(pr, [])[0] == 2

    monkeypatch.setattr(pr, "safe_subprocess_run", lambda **_k: (0, "plain_out", "plain_err"))
    rc1, out1, err1 = call_script_main_captured(pr, ["--cmd", "echo ok"])
    assert (rc1, "plain_out" in out1, "plain_err" in err1) == (0, True, True)

    mirror_dir = tmp_path / "m_root" / "ws"
    mirror_dir.mkdir(parents=True)
    monkeypatch.setattr(itr, "mirror_workspace_to_nvme", lambda *_a, **_k: mirror_dir)
    monkeypatch.setattr(itr, "safe_rmtree", lambda _p: True)
    rc2, out2, _ = call_script_main_captured(pr, ["--overlay-staging", "--workspace-root", str(tmp_path), "--cmd", "echo ov"])
    assert (rc2, "plain_out" in out2) == (0, True)

    mini_ws = _build_mini_tia_ws(tmp_path)
    targets, plan = pr._resolve_grid_isolated_targets(
        SimpleNamespace(full_grid=False, grid_tier="T1", changed=["pytest.ini"], lane_id=None, targets=None),
        mini_ws, ("-q",),
    )
    assert (plan is not None, "tests/test_g0_p0_fast.py" in targets) == (True, True)
    monkeypatch.setattr(itr, "run_detached_pytest", lambda **_k: {"status": "FAIL", "passed": 1, "failed": 1, "errors": 0, "skipped": 0, "deselected": 0, "duration_s": 0.2, "log_file": "f.log", "success": False, "exit_code": 1, "tail": "FAILED test_x"})
    args = SimpleNamespace(workspace_root=str(mini_ws), pytest_args=None, full_grid=False, grid_tier="T1", changed=["pytest.ini"], targets=None, timeout=5.0, coverage=False, overlay_staging=False, lane_id=None, json=False)
    assert pr._run_pytest_isolated_cli(args) == 1
    assert "FAILED test_x" in capsys.readouterr().out
    _exercise_nsg_error_and_posix_branches(tmp_path)


@pytest.mark.integration
def test_g0_itr_mirror_junit_cov_env_and_detached_inproc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-002] Copre isolated_test_runner mirror siblings, junit/cov, env, skip_mirror e run_detached_pytest."""
    from _internal.nk_common import isolated_test_runner as itr

    parent = tmp_path / "NK_Proget_Locale"
    ws, sib = parent / "AppA", parent / "AppB"
    for root in (ws, sib):
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
        (root / ".staging" / "scripts").mkdir(parents=True)
        (root / ".staging" / "scripts" / "s.py").write_text("S = 1\n", encoding="utf-8")
    monkeypatch.setattr(itr, "_is_sibling_projects_parent", lambda p: p == parent)
    m_dir = itr.mirror_workspace_to_nvme(ws, apply_overlay=False, mirror_siblings=True, overlay_siblings=True)
    try:
        assert ((m_dir / ".staging" / "scripts" / "s.py").is_file(), (m_dir.parent / "AppB" / "scripts" / "m.py").is_file()) == (True, True)
    finally:
        itr.safe_rmtree(m_dir.parent)

    monkeypatch.setattr(itr, "_populate_mirror_workspace", lambda *_a, **_k: _raise_exc(RuntimeError, "boom"))
    with pytest.raises(RuntimeError, match="boom"):
        itr.mirror_workspace_to_nvme(ws)

    assert itr._resolve_junit_flag_path(["--junitxml=a.xml"], tmp_path / "d.xml") == ([], Path("a.xml"))
    assert itr._resolve_junit_flag_path(["--junitxml", "b.xml"], tmp_path / "d.xml") == ([], Path("b.xml"))
    assert itr._resolve_junit_flag_path(["-q"], tmp_path / "d.xml")[1] == tmp_path / "d.xml"
    cov_p = tmp_path / "cov.json"
    cov_p.write_text(json.dumps({"totals": {"num_statements": 10, "covered_lines": 8, "num_branches": 4, "covered_branches": 3, "percent_covered": 78.57}}), encoding="utf-8")
    m_ok = itr._extract_pytest_metrics("2 passed in 0.1s", cov_p)
    assert (m_ok["coverage"]["statement_coverage_pct"], m_ok["coverage"]["true_branch_coverage_pct"]) == (80.0, 75.0)
    cov_p.write_text("{corrupt", encoding="utf-8")
    assert "coverage" not in itr._extract_pytest_metrics("1 passed in 0.1s", cov_p)
    (tmp_path / "m_ws" / ".staging").mkdir(parents=True)
    assert str(tmp_path / "m_ws" / ".staging") in itr._prepare_detached_env(tmp_path / "m_ws", apply_overlay=False)["PYTHONPATH"]

    with pytest.raises(ValueError, match="skip_mirror"):
        itr._prepare_detached_mirror(Path("G:/Il mio Drive/Antigravity/NK_Hub"), None, False, None, skip_mirror=True)
    (ws / "tests").mkdir()
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    cmd = itr._build_single_pytest_cmd(["tests/test_a.py"], tmp_path / "bt", [], ["-q"], True, cov_p, tmp_path, ws, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    assert {"-p", "--cov-branch"}.issubset(cmd)
    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setattr(itr, "should_use_parallel_shards", lambda *_a, **_k: [])
    monkeypatch.setattr(itr, "_run_single_detached_proc", lambda *_a, **_k: (0, False, 0.05, "1 passed in 0.05s"))
    res = itr.run_detached_pytest(ws, targets=["tests/test_a.py"], log_dir=tmp_path / "diag", skip_mirror=True)
    assert (res["status"], res["passed"]) == ("PASS", 1)


@pytest.mark.integration
def test_g0_pco_run_tensor_lane_step_and_locked_remove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-005] Copre parallel_cli_ops run_tensor_lane_step, _has_active_queue_item e _locked_remove."""
    from _internal.nk_common import parallel_cli_ops as pco

    with pytest.raises(ValueError, match="lane_id obbligatorio"):
        pco.run_tensor_lane_step("lane-register", tmp_path, None, {})
    with pytest.raises(ValueError, match="booleano"):
        pco.run_tensor_lane_step("lane-register", tmp_path, "pco_l1", {"base_repo_seq": True, "owner_cid": "cid_o"})

    reg = pco.run_tensor_lane_step("lane-register", tmp_path, "pco_l1", {"owner_cid": "cid_o", "base_repo_seq": 1})
    assert (reg["status"], "claim_secret" in reg) == ("OK", True)
    assert pco.run_tensor_lane_step("lane-list", tmp_path, None, {})["count"] >= 1
    assert "cid_c2" in pco.run_tensor_lane_step("lane-authorize-child", tmp_path, "pco_l1", {"owner_cid": "cid_o", "child_cid": "cid_c2"})["record"]["authorized_cids"]
    assert pco.run_tensor_lane_step("lane-claim", tmp_path, "pco_l1", {"child_cid": "cid_c1"}, stdin_secret=reg["claim_secret"])["record"]["claimed_by"] == "cid_c1"
    assert pco.run_tensor_lane_step("lane-claim", tmp_path, "pco_l1", {"conv_id": "cid_o", "refresh": True})["status"] == "OK"
    assert pco.run_tensor_lane_step("lane-release", tmp_path, "pco_l1", {"conv_id": "cid_o"})["released"] is True
    with pytest.raises(ValueError, match="non supportato"):
        pco.run_tensor_lane_step("lane-unknown", tmp_path, "pco_l1", {})

    qp = tmp_path / "q.json"
    qp.write_text(json.dumps({"items": [{"pid": 42}]}), encoding="utf-8")
    assert pco._has_active_queue_item(qp, {42}) is True
    stale_d = tmp_path / "stale_par"
    stale_d.mkdir()
    monkeypatch.setattr(pco.tempfile, "gettempdir", lambda: str(tmp_path))
    rm_res = pco._locked_remove_stale_parallel_dir(stale_d, time.time() + 100.0, set(), set())

    from _internal.nk_common import lane_paths as lpp
    for bad_fn in (
        lambda: lpp.validate_lane_id(""),
        lambda: lpp.validate_lane_id("a..b"),
        lambda: lpp.validate_lane_id("default"),
        lambda: lpp.resolve_staging_dir(tmp_path, lane_id="la", staging_dir=".staging/custom"),
    ):
        with pytest.raises(ValueError):
            bad_fn()
    for got, exp in (
        ((rm_res, not stale_d.exists()), (True, True)),
        (lpp.resolve_staging_dir(tmp_path, lane_id="la")[1], "la"),
        (lpp.extract_lane_id_from_path(tmp_path / ".staging" / "lanes" / "la" / "f.py"), "la"),
        (lpp.extract_lane_id_from_path(tmp_path / ".staging" / "f.py"), None),
        (lpp.is_unsafe_lane_staged_token(".staging/lanes/registry.json"), True),
        (lpp.is_valid_lane_subpath_no_reparse(tmp_path / "outside.py", tmp_path / ".staging"), False),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_pco_preflight_conflicts_waves_and_queue_active(tmp_path: Path) -> None:
    """[C-005] Copre parallel_cli_ops _load_plans_payload, run_preflight_conflicts_or_waves e _is_queue_item_active."""
    from _internal.nk_common import parallel_cli_ops as pco

    assert pco._load_plans_payload("  ", tmp_path) is None
    plan_f = tmp_path / "plans.json"
    plan_f.write_text(json.dumps({"l1": ["scripts/a.py"], "l2": ["scripts/a.py"]}), encoding="utf-8")
    c_ov = pco.run_preflight_conflicts_or_waves("conflicts", tmp_path, "plans.json")
    assert (c_ov["status"], c_ov["severity"]) == ("FAIL", "HARD_CONFLICT")
    assert pco.run_preflight_conflicts_or_waves("conflicts", tmp_path, json.dumps({"candidate_write_set": ["x.py"]}))["status"] == "PASS"
    assert pco.run_preflight_conflicts_or_waves("conflicts", tmp_path, json.dumps(["x.py"]))["status"] == "PASS"
    assert pco._scan_lane_map_conflicts(tmp_path, {}, lambda _r, _w: SimpleNamespace(model_dump=lambda: {"severity": "DISJOINT"}))["status"] == "PASS"

    w_res = pco.run_preflight_conflicts_or_waves("waves", tmp_path, json.dumps({"tasks": [{"task_id": "t1", "declared_write_set": ["a.py"]}], "max_lanes": 2}))
    assert (w_res["status"], w_res["total_tasks"]) == ("PASS", 1)
    assert pco.run_preflight_conflicts_or_waves("waves", tmp_path, None)["status"] == "PASS"
    with pytest.raises(ValueError, match="non valida"):
        pco.run_preflight_conflicts_or_waves("bad_mode", tmp_path)

    assert (
        pco._is_queue_item_active("not_dict", set()),
        pco._is_queue_item_active({"pid": 0}, set()),
        pco._is_queue_item_active({"pid": True}, set()),
        pco._is_queue_item_active({"pid": "bad"}, set()),
        pco._is_queue_item_active({"pid": 42}, {42}),
    ) == (False, False, True, True, True)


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
    _exercise_ipc_contracts_branches()
    assert fm1 == {"name": "NK-S", "tags": ["alpha", 7]} and fm1 == fm2


@pytest.mark.integration
def test_g0_cr_dashboard_modes_counts_and_contracts(tmp_path: Path) -> None:
    """[C-006] Copre catalog_routing (nodes/modes/counts/contracts) e preflight_health_check.temp_gc."""
    from _internal.nk_common import catalog_routing as cr
    from _internal.preflight_health_check import temp_gc as tgc
    cat = load_script_by_relpath("nk_catalog_contracts", "scripts/schemas/nk_catalog_contracts.py")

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

    nodes, modes, counts = cr.get_dashboard_node_map(ws), cr.get_skill_mode_map(ws), cr.get_catalog_counts(ws)
    ok_c = cr.validate_catalog_contracts([{"name": "NK-Test", "description": "Valid", "domain_id": "DOM-01"}], cat.SkillFrontmatterContract)
    bad_c = cr.validate_catalog_contracts([{"name": "NK-Test", "description": "Bad", "domain_id": "DOM-99"}], cat.SkillFrontmatterContract)

    t_root = tmp_path / "t_gc"
    (t_root / "nk_diagnostics").mkdir(parents=True)
    for fn_d, ts_v in (("old.log", 1.0), ("mid.log", 2.0), ("new.log", time.time())):
        fp = t_root / "nk_diagnostics" / fn_d
        fp.write_text("d", encoding="utf-8")
        os.utime(fp, (ts_v, ts_v))
    (t_root / "nk_nvme_base_cache" / "old_h").mkdir(parents=True)
    os.utime(t_root / "nk_nvme_base_cache" / "old_h", (1.0, 1.0))
    (t_root / "nk_2pc_journal_old" / "active_batches").mkdir(parents=True)
    os.utime(t_root / "nk_2pc_journal_old", (1.0, 1.0))
    (t_root / "nk_sandbox_old").mkdir(parents=True)
    os.utime(t_root / "nk_sandbox_old", (1.0, 1.0))
    (ws / ".staging" / "lanes" / "dead_l").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "dead_l" / ".gitkeep").write_text("", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tgc.tempfile, "gettempdir", lambda: str(t_root))
        gc_res = tgc.gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=1)

    for got, exp in (
        ((list(nodes.keys()), nodes[2][0]), ([2], "SkTwo")),
        ((modes["SkHub"], modes["SkBad"], modes["SkTwo"]), ("mode_a", "mode_d", "mode_b")),
        ((counts["skills"], counts["agents"], counts["dashboard_nodes"]), (3, 1, 1)),
        (cr.validate_catalog_contracts([{"x": 1}], None), {"passed": True, "errors": [], "validated": 1}),
        ((ok_c["passed"], ok_c["errors"], bad_c["passed"], len(bad_c["errors"])), (True, [], False, 1)),
        (("old.log" in gc_res["diagnostics_removed"], "old_h" in gc_res["base_cache_removed"], "nk_2pc_journal_old" in gc_res["journals_removed"], "nk_sandbox_old" in gc_res["sandboxes_removed"], "dead_l" in gc_res["lanes_removed"]), (True, True, True, True, True)),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_nsg_local_appdata_drive_and_lock_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-001][C-006] Copre nvme_storage_guards: shell appdata, drive cloud, reparse e POSIX lock/reentry."""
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
    with monkeypatch.context() as mp:
        mp.setattr(nsg, "_probe_win32_drive_cloud", lambda _d: _raise_exc(OSError, "no drive"))
        assert nsg._win32_drive_is_cloud("Z:\\") is False
    with monkeypatch.context() as mp:
        mp.setattr(nsg.sys, "platform", "linux")
        assert (nsg._win32_drive_is_cloud("Z:\\"), nsg.is_cloud_mount_path(""), nsg.is_cloud_mount_path("google/drivefs/x")) == (False, False, True)
        mp.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda _d: 4))
        assert nsg._probe_win32_drive_cloud("X:\\") is True
        mp.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda _d: 3, GetVolumeInformationW=lambda *_a: 0))
        assert nsg._probe_win32_drive_cloud("X:\\") is False
    with monkeypatch.context() as mp:
        mp.setattr(nsg, "resolve_local_appdata_dir", lambda: la)
        assert nsg.ensure_nvme_local_dir("G:/Il mio Drive/p", "sub", create_dir=False) == (la / "nk_hub" / "sub").resolve()
        mp.setattr(nsg, "is_reparse_entry", lambda _p: True)
        with pytest.raises(OSError, match="Reparse"):
            nsg._finalize_nvme_target_dir(la, True)
        with pytest.raises(OSError, match="Reparse"):
            nsg._prepare_posix_lock_path("M1")

    with monkeypatch.context() as mp:
        mp.setattr(nsg.sys, "platform", "win32")
        mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "timeout"))
        with pytest.raises(TimeoutError):
            nsg.FailClosedNamedMutex("Local\\NK_T_Timeout", wait_ms=0).acquire()
        mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "access_denied"))
        with pytest.raises(OSError, match="access_denied"):
            nsg.FailClosedNamedMutex("Local\\NK_T_Err", wait_ms=0).acquire()

    monkeypatch.setattr(nsg.sys, "platform", "linux")
    monkeypatch.setattr(nsg, "_fcntl", SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_a: None))
    m1 = nsg.FailClosedNamedMutex("Local\\NK_T_Posix_Re", wait_ms=10)
    m2 = nsg.FailClosedNamedMutex("Local\\NK_T_Posix_Re", wait_ms=10)
    m1.acquire()
    m2.acquire()
    m2.release()
    m1.release()
    m = nsg.FailClosedNamedMutex("Local\\NK_T_Posix_TO", wait_ms=0)
    monkeypatch.setattr(m, "_try_open_posix_lock", lambda *_a, **_k: _raise_exc(OSError, "busy"))
    with pytest.raises(TimeoutError):
        m.acquire()


@pytest.mark.integration
def test_g0_ae_module_stmts_dotted_roots_and_cache(tmp_path: Path) -> None:
    """[C-001] Copre ast_exports _iter_module_level_statements, dotted edge cases, search_roots e cache."""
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

    plain_f = tmp_path / "plain_dir" / "mod.py"
    plain_f.parent.mkdir(parents=True)
    plain_f.write_text("class Plain:\n    pass\n", encoding="utf-8")
    assert ae.resolve_scripts_search_roots(plain_f) == [plain_f.parent]

    sc = tmp_path / "repo" / "scripts"
    (sc / "_internal" / "p").mkdir(parents=True)
    (sc / "_internal" / "p" / "sub.py").write_text("class SubCls:\n    pass\n" + ("# pad\n" * 5), encoding="utf-8")
    (sc / "_internal" / "p" / "bad.py").write_text("def (\n", encoding="utf-8")
    fac = sc / "fac.py"
    fac.write_text("from _internal.p.bad import X\n_LAZY_EXPORT_MAP = {'SubAlias': ('_internal.p.sub', 'SubCls'), 'Ext': 'json:loads'}\n", encoding="utf-8")
    memo: dict[Path, set[str]] = {}
    c1 = ae.collect_exported_class_names(ast.parse(fac.read_text(encoding="utf-8")), fac, _memo=memo)
    c2 = ae.collect_exported_class_names(ast.parse(fac.read_text(encoding="utf-8")), fac, _memo=memo)

    from _internal.nk_common import io as nk_io, win32_atomic_replace as war
    s_ar, d_ar = tmp_path / "ar_s.txt", tmp_path / "ar_d.txt"
    s_ar.write_text("V1", encoding="utf-8")
    d_ar.write_text("OLD", encoding="utf-8")
    k32_fail = SimpleNamespace(MoveFileExW=lambda *_a: 0, GetLastError=lambda: 999)
    war.win32_atomic_replace_file(s_ar, d_ar, max_retries=1, time_mod=SimpleNamespace(sleep=lambda _s: None, time=lambda: 10.0), kernel32=k32_fail)
    s_ar2 = tmp_path / "ar_s2.txt"
    s_ar2.write_text("V2", encoding="utf-8")
    k32_busy = SimpleNamespace(MoveFileExW=lambda *_a: 0, GetLastError=lambda: war.ERROR_SHARING_VIOLATION)
    with pytest.MonkeyPatch.context() as mp:
        import ctypes
        mp.setattr(ctypes, "get_last_error", lambda: 0)
        war.win32_atomic_replace_file(s_ar2, d_ar, max_retries=1, time_mod=SimpleNamespace(sleep=lambda _s: None, time=lambda: 10.0), kernel32=k32_busy)
        mp.setattr(nk_io.os, "name", "posix")
        posix_p = nk_io.win_long_path(tmp_path / "p.txt")
    u_tgt = tmp_path / "u_err.txt"
    u_tgt.write_text("x", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "unlink", lambda *_a, **_k: _raise_exc(PermissionError, "lock"))
        with pytest.raises(PermissionError):
            nk_io.unlink_with_retry(u_tgt, delays=(0.0,), raise_on_error=True)

    for got, exp in (
        ((c1, c2), (["SubAlias"], ["SubAlias"])),
        (d_ar.read_text(encoding="utf-8"), "V2"),
        (str(posix_p).replace("\\", "/"), str(tmp_path / "p.txt").replace("\\", "/")),
        (nk_io.atomic_write_bytes(tmp_path / "bad_p" / "x.bin", b"1", ensure_parent=False)[0], False),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_lr_validation_authorize_refresh_and_prune_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-005][C-009] Copre lane_registry validazioni, authorize, claim errors, refresh e release."""
    from _internal.nk_common import lane_registry as lr

    assert lr.is_valid_owner_cid(123) is False
    monkeypatch.setenv("NK_PARALLEL_DIR", "  ")
    with pytest.raises(ValueError, match="NK_PARALLEL_DIR"):
        lr._parallel_root()
    monkeypatch.delenv("NK_PARALLEL_DIR", raising=False)
    with pytest.raises(ValueError, match="claim_ttl_sec"):
        lr._validate_claim_ttl(True)
    with pytest.raises(ValueError, match="base_repo_seq"):
        lr._resolve_base_repo_seq(tmp_path, -2)
    assert lr.verify_lane_access(tmp_path, "ok_l1", "auto") == (False, "invalid_or_default_cid")

    reg = lr.register_lane(tmp_path, "ok_l1", "cid_o", base_repo_seq=0)
    assert "cid_helper" in lr.authorize_lane_child(tmp_path, "ok_l1", "cid_o", "cid_helper")["authorized_cids"]
    with pytest.raises(PermissionError, match="non valido"):
        lr.claim_lane(tmp_path, "ok_l1", "cid_c", "wrong_secret", parent_cid="cid_o")
    with pytest.raises(ValueError, match="vuoto"):
        lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_o", claim_token="  ")
    with pytest.raises(PermissionError, match="non valido"):
        lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_o", claim_token="wrong")
    assert lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_o", claim_token=reg["claim_secret"])["last_heartbeat_by"] == "cid_o"

    lr.claim_lane(tmp_path, "ok_l1", "cid_c", reg["claim_secret"])
    with pytest.raises(PermissionError, match="consumato"):
        lr.claim_lane(tmp_path, "ok_l1", "cid_c2", reg["claim_secret"])
    with pytest.raises(PermissionError, match="non verificabile"):
        lr.refresh_lane_claim(tmp_path, "ok_l1", "cid_stranger", claim_token="any")
    with pytest.raises(PermissionError, match="estraneo"):
        lr.release_lane(tmp_path, "ok_l1", "cid_stranger")
    assert lr.release_lane(tmp_path, "ok_l1", None, force=True) is True
    assert lr.release_lane(tmp_path, "ok_l1", "cid_o") is False


@pytest.mark.integration
def test_g0_lr_error_paths_and_authorize_claim_refresh_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-009] Copre lane_registry, lane_paths, lane_leases e lane_lease_probe branches."""
    from _internal.nk_common import lane_lease_probe as llp, lane_leases as ll, lane_paths as lp, lane_registry as lr

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_lr"))
    repo = tmp_path / "repo_lr"
    (repo / ".staging" / "lanes" / "l_err" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_err" / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    now_box = [time.time()]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])

    reg = lr.register_lane(repo, "l_err", "cid_o", declared_write_set=["b.py", " ", "a.py", "a.py"])
    assert reg["declared_write_set"] == ["a.py", "b.py"]
    for fn, exc_t in (
        (lambda: lr.register_lane(repo, "l_badp", "cid_o", parent_cid="auto"), ValueError),
        (lambda: lr.claim_lane(repo, "l_err", "auto", reg["claim_secret"]), ValueError),
        (lambda: lr.claim_lane(repo, "l_err", "cid_c", "  "), ValueError),
        (lambda: lr.claim_lane(repo, "l_err", "cid_c", reg["claim_secret"], parent_cid="cid_wrong"), PermissionError),
        (lambda: lr.authorize_lane_child(repo, "l_err", "cid_other", "cid_c"), PermissionError),
        (lambda: lr.authorize_lane_child(repo, "l_miss", "cid_o", "cid_c"), PermissionError),
        (lambda: lr.refresh_lane_claim(repo, "l_err", "cid_stranger"), PermissionError),
        (lambda: lr.release_lane(repo, "l_err", "auto"), PermissionError),
        (lambda: lp.resolve_staging_dir(repo, lane_id="l_err", staging_dir=".staging/other"), ValueError),
    ):
        with pytest.raises(exc_t):
            fn()

    dot_tmp = repo / "scripts" / ".staging_a.py.tx_1.tmp"
    lr.register_lane(repo, "l_err_live", "cid_live_o", declared_write_set=["scripts/a.py"])
    l_rec = ll.register_runtime_lease(repo, lane_id="l_err_live", pid=os.getpid(), ports=[8199], conversation_id="cid_live")
    dot_tmp.parent.mkdir(parents=True, exist_ok=True)
    dot_tmp.write_text("x", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(ll, "_load_kernel32_proc", lambda: SimpleNamespace(OpenProcess=lambda *_a: 0, CloseHandle=lambda _h: True))
        mp.setattr(ll, "_get_win32_last_error", lambda: 5)
        w32_res = (ll.get_process_create_time_epoch(0), ll.get_process_create_time_epoch(123), ll._is_pid_running_os(123))
        mp.setattr(ll.sys, "platform", "linux")
        mp.setitem(sys.modules, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(create_time=lambda: 100.0)))
        mp.setattr(ll.os, "kill", lambda *_a: _raise_exc(PermissionError, "perm"))
        pos_res = (ll.get_process_create_time_epoch(123), ll._is_pid_running_os(123), ll.is_pid_lease_alive(123, 50.0))
    for got, exp in (
        (lp.extract_lane_id_from_path(repo / ".staging" / "lanes" / "l_err" / "x.py"), "l_err"),
        (lp.is_unsafe_lane_staged_token(".staging/lanes/registry.json"), True),
        (lp.is_valid_lane_subpath_no_reparse((repo / ".staging" / "lanes" / "l_err" / "scripts" / "a.py").resolve(), (repo / ".staging").resolve()), True),
        ("cid_live" in ll.get_active_leased_conversation_ids(repo), True),
        (ll._is_pid_running_os(99999999), False),
        (llp.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=dot_tmp.stat().st_mtime + 1.0), True),
        (w32_res, (None, None, True)),
        (pos_res, (100.0, True, False)),
        (ll._prune_stale_leases({"bad": "x", "old": {"updated_at": 1.0, "ttl_sec": 5.0}}, 100.0), True),
        (ll.release_runtime_lease(l_rec["lease_id"]), True),
        (len(llp.resolve_epistemic_conflict_paths(repo, "l_err")), 2),
    ):
        assert got == exp

    now_box[0] += 8000.0
    with pytest.raises(TimeoutError, match="Lease TTL"):
        lr.authorize_lane_child(repo, "l_err", "cid_o", "cid_c")
    with pytest.raises(TimeoutError, match="Lease TTL"):
        lr.refresh_lane_claim(repo, "l_err", "cid_o")
    assert lr.release_lane(repo, "l_err", None, force=True) is True


@pytest.mark.integration
def test_g0_ae_collect_exported_classes_cycles_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-008][C-009] Copre ast_exports (resolve_dotted, cicli, cache) e nk_common.io (win_long_path, retry, read_json_safe)."""
    from _internal.nk_common import ast_exports as ae, io as nk_io

    ws = tmp_path / "ae_ws"
    stg_sc, prod_sc = ws / ".staging" / "scripts", ws / "scripts"
    (stg_sc / "_internal" / "cyc").mkdir(parents=True)
    (prod_sc / "_internal" / "cyc").mkdir(parents=True)
    (stg_sc / "_internal" / "cyc" / "__init__.py").write_text("class InitC:\n    pass\n", encoding="utf-8")
    (stg_sc / "_internal" / "cyc" / "a.py").write_text("from .b import ClsB as AliasB\nclass ClsA:\n    pass\n", encoding="utf-8")
    (stg_sc / "_internal" / "cyc" / "b.py").write_text("from .a import ClsA\nclass ClsB:\n    pass\n", encoding="utf-8")
    (prod_sc / "_internal" / "cyc" / "prod_only.py").write_text("class ProdC:\n    pass\n", encoding="utf-8")

    stg_other = ws / ".staging" / "other" / "x.py"
    stg_other.parent.mkdir(parents=True)
    stg_other.write_text("", encoding="utf-8")
    assert ae.resolve_scripts_search_roots(stg_other)[0].resolve() == stg_sc.resolve()
    assert ae.resolve_scripts_search_roots(prod_sc / "_internal" / "cyc" / "prod_only.py")[0].resolve() == stg_sc.resolve()
    assert ae.resolve_dotted_module_file("..bad", [stg_sc], cur_dir=stg_sc) is None
    assert ae.resolve_dotted_module_file("_internal.cyc:InitC", [stg_sc]) == (stg_sc / "_internal" / "cyc" / "__init__.py").resolve()
    assert ae.resolve_dotted_module_file(".", [stg_sc], cur_dir=stg_sc / "_internal" / "cyc", alias_name="*") is None

    ae._CLASS_EXPORT_CACHE.clear()
    a_p = stg_sc / "_internal" / "cyc" / "a.py"
    cls1 = ae.collect_exported_class_names(ast.parse(a_p.read_text(encoding="utf-8")), a_p)
    assert cls1 == ["ClsA", "AliasB"] and ae.collect_exported_class_names(ast.parse(a_p.read_text(encoding="utf-8")), a_p) == cls1

    long_p = nk_io.win_long_path(ws / ("sub_" * 60) / "f.json")
    assert (os.name != "nt" or str(long_p).startswith("\\\\?\\"), nk_io._is_retryable_os_error(PermissionError("p")), nk_io._is_retryable_os_error(OSError(2, "nf"))) == (True, True, False)
    arr_j = ws / "arr.json"
    arr_j.write_text("[1, 2]", encoding="utf-8")
    assert (nk_io.read_json_safe(arr_j, require_dict=True), nk_io.read_json_safe(arr_j, reparse_check=lambda _p: True), nk_io.atomic_write_bytes(arr_j, b"x", reparse_check=lambda _p: True)[1]) == (None, None, "reparse_guard")
    monkeypatch.setattr(nk_io.os, "replace", lambda *_a: _raise_exc(PermissionError, "busy"))
    assert nk_io.atomic_write_text(ws / "fail.txt", "hi", delays=(0.0,))[0] is False
    assert nk_io.unlink_with_retry(ws / "no_such_f.txt") is True


@pytest.mark.integration
def test_g0_pco_lane_steps_and_waves_edge_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-005][C-009][C-010] Copre parallel_cli_ops (claim, conflicts, waves) e tas_ssot_io (JUnit, dot, JSONL tail)."""
    from _internal.nk_common import parallel_cli_ops as pco, tas_ssot_io as tio
    from schemas.dual_ledgers_models import TaskDAGNode

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_pco"))
    repo = tmp_path / "repo_pco"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "m_a.py").write_text("from m_b import f_b\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "bad lane!").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "lb" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "la" / "scripts" / "m_a.py").write_text("from m_b import f_b\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "lb" / "scripts" / "m_b.py").write_text("def f_b():\n    return 1\n", encoding="utf-8")

    reg = pco.run_tensor_lane_step("lane-register", repo, None, {"lane_id": "la", "owner_cid": "cid_o", "claim_ttl_sec": 20, "base_repo_seq": 0, "authorized_cids": ["cid_c1"], "declared_write_set": ["scripts/m_a.py"]})
    assert pco.run_tensor_lane_step("lane-claim", repo, "la", {"child_cid": "cid_c1", "claim_secret": reg["claim_secret"]})["record"]["claimed_by"] == "cid_c1"
    assert pco.run_tensor_lane_step("lane-release", repo, "la", {"force": True})["released"] is True
    assert ("bad lane!" not in pco._discover_staged_lanes_write_sets(repo), pco.run_preflight_conflicts_or_waves("conflicts", repo, None)["severity"]) == (True, "SEMANTIC_COUPLED")

    node_pre = TaskDAGNode.create("t_pre", "edit", "NK-Builder-Agent", declared_write_set=["x.py"]).model_dump()
    w_res = pco.run_preflight_conflicts_or_waves("waves", repo, json.dumps({"nodes": [node_pre], "max_lanes": 2, "parent_lane_prefix": "g0"}))
    assert (w_res["status"], w_res["total_tasks"]) == ("PASS", 1)

    bad_del = tmp_path / "bad_del.json"
    bad_del.write_text('{"deleted_files": [123]}', encoding="utf-8")
    with pytest.raises(ValueError, match="stringa"):
        tio.parse_deleted_files_manifest(bad_del)
    ok_del = tmp_path / "ok_del.json"
    ok_del.write_text('["./a.py", "  "]', encoding="utf-8")
    bad_xml = tmp_path / "bad.xml"
    bad_xml.write_text("<not_xml", encoding="utf-8")
    with pytest.raises(ValueError, match="corrotto"):
        tio.parse_junit_xml_summary(bad_xml)
    ok_xml = tmp_path / "ok.xml"
    ok_xml.write_text('<testsuite tests="3" failures="1" errors="0" skipped="1"/>', encoding="utf-8")
    big_j = tmp_path / "big_tail.jsonl"
    big_j.write_text('{"a": 1}\n' + (" " * 600) + '{"b": 2}\n', encoding="utf-8")
    empty_j = tmp_path / "empty_t.jsonl"
    empty_j.write_text("", encoding="utf-8")
    for got, exp in (
        (tio.parse_deleted_files_manifest(tmp_path / "miss_del.json"), []),
        (tio.parse_deleted_files_manifest(ok_del), ["./a.py"]),
        (tio.parse_junit_xml_summary(ok_xml)["skipped"], 1),
        (tio.parse_pytest_summary(None, "..Fs [100%]\n", "")["total"], 4),
        (tio.parse_pytest_summary(None, "==== 2 passed, 1 xfailed in 0.5s ====", "")["xfailed"], 1),
        (tio.parse_pytest_summary("", "", ok_xml)["total"], 3),
        (tio.read_last_jsonl_entry(big_j, chunk_size=256), {"b": 2}),
        (tio.read_last_jsonl_entry(empty_j), None),
        (tio.read_last_jsonl_entry(tmp_path / "no_j.jsonl"), None),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_cts_legacy_migration_repair_and_range_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-009] Copre commit_train_store tail chunk >8KB, line errors, repair, seqlock e changed_files_range."""
    from _internal.nk_common import commit_train_store as cts

    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(tmp_path / "cts.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    assert cts._read_last_history_entry(tmp_path / "empty.jsonl") is None
    big_p = tmp_path / "big.jsonl"
    big_p.write_text("x" * 9000, encoding="utf-8")
    assert cts._read_last_history_entry(big_p) is None
    big_p.write_text("x" * 9000 + "\n[1, 2]\n", encoding="utf-8")
    assert cts._read_last_history_entry(big_p) is None
    with pytest.raises(ValueError, match="non oggetto"):
        cts._parse_history_line_unlocked("[1]\n", 1, 0, big_p, False)

    repo = tmp_path / "repo_cts"
    repo.mkdir()
    key_b = cts._read_key_bytes(cts.ensure_commit_train_hmac_key())
    h12 = cts.repo_path_hash12(repo.resolve())
    assert cts.has_commit_train_store(repo) is False
    leg_dir = repo / "nk_tracking" / "commit_train"
    leg_dir.mkdir(parents=True)
    leg_head = {"seq": 0, "repo_hash12": h12, "seqlock_seq": 0, "seqlock_writing": False}
    leg_head["hmac_sha256"] = cts.sign_commit_train_payload(leg_head, key_b)
    (leg_dir / "head.json").write_text(json.dumps(leg_head), encoding="utf-8")
    assert cts.has_commit_train_store(repo) is True

    bad_head = tmp_path / "bad_h.json"
    bad_head.write_text("{bad", encoding="utf-8")
    assert cts._head_needs_crash_repair(h12, bad_head, 1, key_b) is True
    bad_head.write_text(json.dumps({"seq": 0, "repo_hash12": h12}), encoding="utf-8")
    assert cts._head_needs_crash_repair(h12, bad_head, 1, key_b) is True
    bad_head.write_text(json.dumps({"seq": 1, "repo_hash12": "wrong"}), encoding="utf-8")
    assert cts._head_needs_crash_repair(h12, bad_head, 2, key_b) is False

    e1, _ = cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="M1", committed_files=["scripts/a.py"], deleted_files=["scripts/old.py"], staging_manifest_sha256="a" * 64)
    e1_rep, _ = cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="M1", committed_files=["scripts/a.py"], deleted_files=["scripts/old.py"], staging_manifest_sha256="a" * 64)
    sl1 = cts.set_commit_train_seqlock(repo, writing=True)
    sl2 = cts.set_commit_train_seqlock(repo, writing=False)
    changed_cf, cf_map = cts.compute_changed_files_range(repo, 0, 1)
    _, head_p, hist_p = cts.resolve_commit_train_paths(repo.resolve())
    head_obj = json.loads(head_p.read_text(encoding="utf-8"))
    head_obj["seq"] = 99
    head_p.write_text(json.dumps(head_obj), encoding="utf-8")
    ok_bad, _, errs_bad = cts.verify_commit_train_chain(repo)
    for got, exp in (
        (e1["seq"], 1), (e1_rep["batch_id"], "b1"), (sl1["seqlock_writing"], True),
        (sl2["seqlock_writing"], False), ("scripts/a.py" in changed_cf, True),
        (cf_map["scripts/old.py"], "scripts/old.py"), (ok_bad, False), (bool(errs_bad), True),
    ):
        assert got == exp
    hist_p.unlink()
    with pytest.raises(ValueError, match="corrotta"):
        cts.append_commit_train_entry(repo, batch_id="b2", lane_id="l1", milestone="M2", committed_files=[], deleted_files=[], staging_manifest_sha256="b" * 64)


@pytest.mark.integration
def test_g0_pr_ensure_paths_reconfigure_and_cli_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-004][C-008][C-009] Copre platform_runner CLI/overlay, --pid lease, heartbeat e env_capability_probe."""
    import subprocess
    _ = isolated_nk_env
    pr = load_nk_script_module("platform_runner")
    scds = load_nk_script_module("safe_cleanup_dev_servers")
    ahs = load_nk_script_module("async_heartbeat_signaler")
    ep = load_nk_script_module("env_capability_probe")

    import _internal as _int_pkg
    orig_sys_path = list(sys.path)
    orig_int_path = list(_int_pkg.__path__)
    fake_stg_sc = tmp_path / ".staging" / "scripts"
    (fake_stg_sc / "_internal" / "nk_common").mkdir(parents=True)
    try:
        pr._prepend_stg_pkg_paths(fake_stg_sc)
        assert str(fake_stg_sc / "_internal") in list(_int_pkg.__path__)
    finally:
        sys.path[:] = orig_sys_path
        _int_pkg.__path__[:] = orig_int_path

    with monkeypatch.context() as mp:
        mp.setattr(pr.sys, "platform", "linux")
        assert (pr._win32_detached_flags(), pr._normalize_python_command("python.exe -u run.py"), pr._normalize_python_command("echo hi")) == (0, "python.exe -u run.py", "echo hi")

    with monkeypatch.context() as mp:
        bad_proc = SimpleNamespace(children=lambda recursive=True: [SimpleNamespace(kill=lambda: _raise_exc(RuntimeError, "c"))], kill=lambda: _raise_exc(RuntimeError, "p"))
        mp.setattr(subprocess, "run", lambda *_a, **_k: _raise_exc(OSError, "no taskkill"))
        mp.setitem(sys.modules, "psutil", SimpleNamespace(Process=lambda _p: bad_proc))
        pr._kill_process_tree_sync(99999)

    monkeypatch.setattr(pr, "safe_subprocess_run", lambda **_k: (0, "ok_cli", ""))
    monkeypatch.setattr(sys, "argv", ["platform_runner.py", "--cmd", "echo ok", "--cwd", str(tmp_path), "--no-capture"])
    rc_pr = pr.main()

    rc1, out1, _ = call_script_main_captured(scds, ["--workspace-root", str(tmp_path), "--lane-id", "g0_p", "--lease-op", "register", "--pid", str(os.getpid()), "--ports", "8124", "--json"])
    reg_d = json.loads(out1)
    call_script_main_captured(scds, ["--workspace-root", str(tmp_path), "--lane-id", "g0_p", "--lease-op", "release", "--json"])
    sig = ahs.AsyncHeartbeatSignaler(step_name="wd3_hb", telemetry_file=tmp_path / "hb_wd3.jsonl")
    dump_d = json.loads(sig.dump_diagnostics().read_text(encoding="utf-8"))
    rc_ep, out_ep, _ = call_script_main_captured(ep, ["--json", "--export", str(tmp_path / "probe.json")])
    ep_d = json.loads(out_ep)
    rc_m1, out_m1, _ = call_script_main_captured(ep, ["--check-module", "json", "--json"])
    rc_m0, _, _ = call_script_main_captured(ep, ["--check-module", "nk_no_such_mod_xyz"])
    for got, exp in (
        (rc_pr, 0), (rc1, 0), (reg_d["lease"]["pid"], os.getpid()),
        (hasattr(sig, "_stop_event"), True), (isinstance(dump_d.get("threads"), dict), True),
        (rc_ep, 0), (ep_d["summary"]["status"], "PASS"), ("core_hub_modules" in ep_d, True),
        (rc_m1, 0), (json.loads(out_m1)["available"], True), (rc_m0, 1), ("STATUS: PASS" in ep.format_human_readable(ep_d), True),
    ):
        assert got == exp
    _exercise_ast_exports_and_grid_tia_branches(tmp_path)


@pytest.mark.integration
def test_g0_wp_cim_proc_and_cleanup_cli_posix_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-001][C-002] Copre _query_win32_cim_processes, _scan_ports_compat, POSIX/Win32 kill_pid_tree, dry-run e lease text."""
    from _internal.safe_cleanup_dev_servers import cleanup_cli as cc, win32_proc as wp

    ws = tmp_path / "ws_wp"
    ws.mkdir()
    monkeypatch.setattr(wp.sys, "platform", "win32")
    monkeypatch.setattr(wp.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=json.dumps({"ProcessId": 77, "Name": "Python.exe", "CommandLine": "python a.py", "ExecutablePath": "C:/py.exe"})))
    tok = wp._CIM_BATCH_CACHE.set({88: ("python.exe", str(ws / "a.py").lower(), "")})
    with monkeypatch.context() as mp:
        mp.setattr(wp, "_HAS_PSUTIL", False)
        try:
            hit_cim = wp.is_target_workspace_process(88, ws, strict_scope=True)
        finally:
            wp._CIM_BATCH_CACHE.reset(tok)
    cim_ok = wp._query_win32_cim_processes([77])[77][0]
    monkeypatch.setattr(wp.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=1, stdout=""))
    cim_empty = (wp._query_win32_cim_processes([77]), wp._query_win32_cim_processes([]))

    monkeypatch.setattr(cc, "_HAS_PSUTIL", True)
    monkeypatch.setattr(cc, "psutil", SimpleNamespace(net_connections=lambda **_k: _raise_exc(OSError, "denied")))
    monkeypatch.setattr(cc, "_call_netstat_scan", lambda **_k: {555})
    rng_pids = cc.scan_listening_port_range(8000, 8090, workspace_root=ws, strict_scope=True, lane_id="la")
    set_pids = cc.get_pids_listening_on_ports([8000], workspace_root=ws, strict_scope=False)

    k_zero = (cc.kill_pid_tree(0), cc.kill_pid_tree(os.getpid()))
    monkeypatch.setattr(cc.sys, "platform", "win32")
    monkeypatch.setattr(cc.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
    k_w32 = cc.kill_pid_tree(999991)

    monkeypatch.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {999991})
    rc_dry = cc.main(["--workspace-root", str(ws), "--ports", "8000", "--dry-run", "--json"])
    payload = json.loads(capsys.readouterr().out)

    killed: list[int] = []
    monkeypatch.setattr(cc.sys, "platform", "linux")
    child_ps = SimpleNamespace(kill=lambda: killed.append(5556))
    monkeypatch.setattr(cc, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(children=lambda recursive=True: [child_ps], kill=lambda: killed.append(5555))))
    k_pos_ps = cc.kill_pid_tree(5555)
    monkeypatch.setattr(cc, "psutil", None)
    with monkeypatch.context() as mp:
        mp.setattr(cc.os, "kill", lambda p, _s: killed.append(p))
        k_pos_os = cc.kill_pid_tree(4444)

    cc._print_cleanup_text([8000], {999991}, [999991], False)
    out_t = capsys.readouterr().out
    rc_reg = cc.main(["--workspace-root", str(ws), "--lane-id", "l_txt", "--lease-op", "register", "--ports", "8111", "--json"])
    rc_lst = cc.main(["--workspace-root", str(ws), "--lane-id", "l_txt", "--lease-op", "list"])
    out_l = capsys.readouterr().out
    rc_rel = cc.main(["--workspace-root", str(ws), "--lane-id", "l_txt", "--lease-op", "release", "--json"])
    _ = capsys.readouterr().out
    for got, exp in (
        (cim_ok, "python.exe"), (hit_cim, True), (cim_empty, ({}, {})),
        (rng_pids, {555}), (set_pids, {555}), (k_zero, (False, False)), (k_w32, True),
        ((rc_dry, payload["detected_pids"], payload["terminated_pids"]), (0, [999991], [])),
        ((k_pos_ps, k_pos_os, killed), (True, True, [5556, 5555, 4444])),
        (("TERMINATO" in out_t, rc_reg, rc_lst, "[LEASE-LIST] OK" in out_l, rc_rel), (True, 0, 0, True, 0)),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_itr_mirror_ignore_reparse_and_parallel_shards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-002][C-003] Copre isolated_test_runner, nvme_mirror_helpers e pytest_parallel."""
    from _internal.nk_common import isolated_test_runner as itr, nvme_mirror_helpers as nmh, pytest_parallel as pp

    ws = tmp_path / "ws_nmh"
    (ws / "01_blueprint").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "tests").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    assert ("01_blueprint" in nmh._iter_mirror_subdir_names(ws), nmh._is_safe_local_dir(tmp_path.parent / "outside_nmh", tmp_path)) == (True, False)
    assert nmh._resolve_mirror_targets(tmp_path / "m_dir", ws, ["./m_dir/tests/t.py", str(ws / ".staging/lanes/la/tests/test_a.py")]) == ["tests/t.py", "tests/test_a.py"]

    j_root, target_out = tmp_path / "rm_root", tmp_path / "out_keep"
    (j_root / "sub").mkdir(parents=True)
    target_out.mkdir()
    (target_out / "keep.txt").write_text("safe", encoding="utf-8")
    junc = j_root / "sub" / "junc"
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target_out), str(junc))
    else:
        junc.symlink_to(target_out, target_is_directory=True)
    assert (nmh.safe_rmtree(j_root), not j_root.exists(), (target_out / "keep.txt").is_file()) == (True, True, True)

    monkeypatch.setattr(itr, "should_use_parallel_shards", lambda *_a, **_k: ["tests/test_a.py"])
    monkeypatch.setattr(itr, "run_parallel_pytest_shards", lambda **_k: {"rc": 0, "timed_out": False, "duration_s": 0.1, "log_text": "1 passed in 0.1s"})
    res = itr.run_detached_pytest(ws, targets=["tests/test_a.py"], apply_overlay=True, lane_id="la", log_dir=tmp_path / "diag", keep_mirror=True)
    try:
        assert (res["status"], res["mirror_cleaned"]) == ("PASS", False)
    finally:
        nmh.safe_rmtree(Path(res["mirror_dir"]).parent)

    for outcomes, exp in (([], (5, False)), ([{"rc": 0, "timed_out": True}], (-1, True)), ([{"rc": 0}, {"rc": 2}], (2, False)), ([{"rc": 5}], (5, False)), ([{"rc": 5}, {"rc": 0}], (0, False))):
        assert pp._aggregate_worker_outcomes(outcomes) == exp
    log_p = tmp_path / "comb.log"
    ro_f = tmp_path / "ro_file.txt"
    ro_f.write_text("ro", encoding="utf-8")
    nmh._handle_rm_readonly(lambda _p: None, str(ro_f), None)
    del_set_bad = nmh._load_deleted_set(tmp_path / "no_stg")
    killed_t: list[int] = []
    pp._terminate_timed_out_proc(SimpleNamespace(pid=77, kill=lambda: None, wait=lambda timeout=2.0: None), killed_t.append)
    for got, exp in (
        (pp._write_combined_log([{"log": "L1\n"}, {"log": ""}], log_p), "L1\n"),
        (pp._resolve_parallel_env({}, True)["PYTEST_DISABLE_PLUGIN_AUTOLOAD"], "1"),
        (pp._resolve_eff_repo_key(" rk ", ws), "rk"),
        (killed_t, [77]),
        (del_set_bad, set()),
        (nmh._is_mirror_ignored_name("x.pyc", tmp_path, False), True),
        (nmh.safe_rmtree(tmp_path / "absent_rm"), True),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_cat_loader_shards_rehydrate_and_routing_rules(tmp_path: Path) -> None:
    """[C-006][C-010] Copre catalog_loader, catalog_routing e grid_tia_audit."""
    from _internal.nk_common import catalog_loader as cl, catalog_routing as cr, grid_tia_audit as gta

    cl.clear_catalog_cache()
    ws = tmp_path / "cat_ws"
    shards_d = ws / ".staging" / "nk_genome" / "shards"
    shards_d.mkdir(parents=True)
    (ws / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"shards": {"DOM-00": {}, "DOM-03": {}, "DOM-06": {}}}), encoding="utf-8")
    (shards_d / "DOM-00.json").write_text(json.dumps({"milestone_anchor_id": "MS-1", "global_hygiene_profile": {"ok": 1}, "docs_and_setup_index": []}), encoding="utf-8")
    (shards_d / "DOM-03.json").write_text(json.dumps({
        "domain": {"domain_id": "DOM-03", "name": "Build", "primary_skill": "NK-Builder", "keywords": ["build"]},
        "intent_dispatch_table": {"_routes": [["NK-Builder", "mode_a", ["patch"]]], "fix": "mode_b", "custom": {"domain_id": "DOM-03"}},
        "skills_index": {"NK-Builder": {"dashboard_node": 3, "native_subagent": "NK-Builder-Agent", "priority_keywords": ["build"], "routing_keywords": ["code"]}},
        "scripts_index": {"a.py": {"role": "cli"}}, "native_agents_index": {"NK-Builder-Agent": {"tier": "L1"}},
    }), encoding="utf-8")
    (shards_d / "DOM-06.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")

    man = cl.load_registry_manifest(ws, rehydrate=True)
    assert (man["milestone_anchor_id"], len(cl.load_all_domain_shards(ws)), cl.load_domain_shard("", ws)) == ("MS-1", 3, {})
    assert ("patch" in man["intent_dispatch_table"], man["scripts_index"]["a.py"]["path"]) == (True, "scripts/a.py")
    rules = cr.get_skill_routing_rules(ws)
    assert (len(rules), rules[0][0], "build" in rules[0][4]) == (1, "NK-Builder", True)
    empty_ws = tmp_path / "empty_cat"
    empty_ws.mkdir()
    assert cr.get_catalog_counts(empty_ws)["skills"] >= 11

    t_p = tmp_path / "t_count.py"
    t_p.write_text("@pytest.mark.parametrize('x', [1, 2, 3])\ndef test_p(x):\n    pass\n# C-001\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["./NK_Hub/scripts/del.py"]}), encoding="utf-8")

    from _internal.nk_common import lane_registry as lr_p, preflight_conflict_predictor as pcp
    syn_err = pcp.extract_python_imported_targets("def (:\n", file_rel="bad.py")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_pcp"))
        (ws / ".staging" / "lanes" / "lp_a" / "scripts").mkdir(parents=True)
        (ws / ".staging" / "lanes" / "lp_a" / "scripts" / "svc_a.py").write_text("from pkg_b import target_fn\n", encoding="utf-8")
        (ws / "scripts").mkdir(parents=True, exist_ok=True)
        (ws / "scripts" / "pkg_b.py").write_text("def target_fn():\n    return 1\n", encoding="utf-8")
        lr_p.register_lane(ws, "lp_a", "cid_pcp", declared_write_set=["scripts/svc_a.py"])
        pcp_ov = pcp.predict_lane_conflicts(ws, ["scripts/svc_a.py"])
        pcp_sc = pcp.predict_lane_conflicts(ws, ["scripts/pkg_b.py"])
        c_imp = pcp._check_semantic_pair({"file_rel": "a.py", "imported_modules": ["m_b"], "module_tokens": set(), "defined_symbols": [], "imported_names": []}, {"file_rel": "b.py", "imported_modules": [], "module_tokens": {"m_b"}, "defined_symbols": [], "imported_names": []}, "lx")
        s_dep = pcp._check_semantic_pair({"file_rel": "a.py", "imported_modules": ["pkg.b"], "module_tokens": set(), "defined_symbols": [], "imported_names": ["fn_x"]}, {"file_rel": "b.py", "imported_modules": [], "module_tokens": {"b"}, "defined_symbols": ["fn_x"], "imported_names": []}, "lx")
        r_dep = pcp._check_semantic_pair({"file_rel": "a.py", "imported_modules": [], "module_tokens": {"a"}, "defined_symbols": ["fn_y"], "imported_names": []}, {"file_rel": "b.py", "imported_modules": ["pkg.a"], "module_tokens": set(), "defined_symbols": [], "imported_names": ["fn_y"]}, "lx")

    for got, exp in (
        (gta._count_def_tests_ast(t_p), (3, {"C-001"})), (gta._load_deleted_set(ws / ".staging"), {"scripts/del.py"}),
        (bool(syn_err["parse_error"]), True), (bool(pcp_ov.hard_conflicts), True),
        (bool(pcp_sc.semantic_couplings), True), (c_imp["reason"].startswith("candidate_imports"), True),
        ((s_dep["reason"], r_dep["reason"]), ("symbol_contract_dependency", "reverse_symbol_dependency")),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_ssot_gov_baseline_alignment_and_tombstones(tmp_path: Path) -> None:
    """[C-006][C-007] Copre ssot_governance e oracle_lock (write/verify/EOL/escape/reparse/mutex)."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.preflight_health_check import ssot_governance as sg

    ext = tmp_path / "ext_app"
    (ext / "src_app").mkdir(parents=True)
    (ext / "nk_tracking").mkdir(parents=True)
    (ext / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"unit_tests_total": {"value": 10}, "unit_tests_pass_pct": {"value": 100.0}}}), encoding="utf-8")
    chk_ext = SimpleNamespace(workspace_root=ext, baseline_file=ext / "nk_tracking" / "quality_baseline.json", _get_expected_skills_count=lambda: 11)

    ws = tmp_path / "hub_sg"
    (ws / ".staging" / ".agents" / "skills" / "Sk1").mkdir(parents=True)
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text(f"## [RULE-01] R\nv{sg.VERSION}\n", encoding="utf-8")
    (ws / ".staging" / ".agents" / "skills" / "Sk1" / "SKILL.md").write_text("version: 0.0.1\n[RULE-99]\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps([123]), encoding="utf-8")
    chk = SimpleNamespace(workspace_root=ws, baseline_file=ws / "nk_tracking" / "quality_baseline.json", _get_expected_skills_count=lambda: sg.get_expected_skills_count(ws), _collect_agents_overlay=lambda: sg.collect_agents_overlay(chk), _resolve_overlay_file=lambda rel: sg.resolve_overlay_file(ws, rel))
    res = sg.check_ssot_governance(chk)

    ol_dir = tmp_path / "ol_pkg" / "tests"
    ol_dir.mkdir(parents=True)
    (ol_dir / "t.py").write_bytes(b"a\r\nb\r\n")
    (ol_dir.parent / "sib.py").write_text("S = 1\n", encoding="utf-8")
    lf_sha = ol.compute_lf_sha256(ol_dir / "t.py")
    lock_p = ol_dir.parent / "oracle_lock.json"
    wr_ok = ol.write_oracle_lock_manifest(lock_p, ol_dir, {"t.py": lf_sha, "../sib.py": ol.compute_lf_sha256(ol_dir.parent / "sib.py")})
    v_ok = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    (ol_dir / "added.py").write_text("A = 1\n", encoding="utf-8")
    v_add = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    (ol_dir / "t.py").write_text("CHANGED\n", encoding="utf-8")
    v_mod = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    lock_p.write_text(json.dumps({"files": {"../../out.py": "a" * 64, "bad": "bad"}, "combined_sha256": "0" * 64}), encoding="utf-8")
    v_esc = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    lock_p.write_text("{bad", encoding="utf-8")
    v_bad_j = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ol.sys, "platform", "linux")
        pos_lk = ol._acquire_lock_mutex_state(ol_dir)
        mp.setattr(ol, "_lock_mutex", lambda _r: (_ for _ in ()).throw(TimeoutError("busy")))
        v_mtx = ol.verify_oracle_lock_manifest(lock_p, ol_dir)
    for got, exp in (
        (sg.check_baseline_alignment(chk_ext)["external_app"], True),
        ((res["passed"], bool(res["tombstone_error"]), bool(res["version_mismatches"]), "RULE-99" in res["orphan_rule_refs"]), (False, True, True, True)),
        ((ol.write_oracle_lock_manifest(lock_p, ol_dir, {})["error"], ol.sha256_eol_matches(ol_dir / "missing.py", "a" * 64)), ("empty_files_map", False)),
        ((wr_ok["passed"], v_ok["passed"], "added:added.py" in v_add["mismatches"], "modified:t.py" in v_mod["mismatches"]), (True, True, True, True)),
        ((any("escaped:" in m for m in v_esc["mismatches"]), v_bad_j["status"], pos_lk[1], v_mtx["status"]), (True, "FAIL: oracle_lock corrupt", True, "FAIL: oracle_lock mutex")),
    ):
        assert got == exp


@pytest.mark.integration
def test_g0_api_cache_retry_context_headers_and_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-009] Copre deterministic_api_cache WAL, TTL, scope isolati, context manager, header corrotti e retry."""
    import sqlite3
    _ = isolated_nk_env
    dac = load_nk_script_module("deterministic_api_cache")
    monkeypatch.delenv("NK_FORCE_NETWORK_REFRESH", raising=False)

    with dac.DeterministicApiCache(db_path=tmp_path / "ctx.db", ttl_seconds=60.0) as cache:
        cache.set("/v1/ping", 200, '{"ok":true}', headers={"x-nk": "1"})
        assert (cache.get("/v1/ping"), cache.health_check(), cache.get("/v1/ping", force_refresh=True)) == ((200, '{"ok":true}', {"x-nk": "1"}), True, None)
        cache.set("/v1/a", 200, "body1", headers={"h": "1"})
        cache.set("/v1/a", 201, "body2", headers={"h": "2"})
        assert (cache.get("/v1/a"), cache.get_stats()["entries"], cache.get_stats()["total_hits"] >= 2) == ((201, "body2", {"h": "2"}), 2, True)
        with cache._connection() as conn:
            conn.execute("UPDATE api_cache SET response_headers = '{bad' WHERE endpoint = '/v1/a'")
        assert cache.get("/v1/a")[2] == {}
        monkeypatch.setenv("NK_FORCE_NETWORK_REFRESH", "1")
        assert cache.get("/v1/a") is None
        monkeypatch.delenv("NK_FORCE_NETWORK_REFRESH")
        monkeypatch.setattr(dac.time, "sleep", lambda _s: None)
        it = iter((sqlite3.OperationalError("locked"), "ok"))
        assert cache._run_with_sqlite_retry(lambda _c: (_ for _ in ()).throw(v) if isinstance((v := next(it)), BaseException) else v) == "ok"
        assert cache.clear() == 2

    exp_cache = dac.DeterministicApiCache(db_path=tmp_path / "exp.db", ttl_seconds=-1.0)
    exp_cache.set("/v1/stale", 200, "old")
    assert exp_cache.get("/v1/stale") is None
    exp_cache.close()
    sc1, sc2 = dac.DeterministicApiCache(scope="g0_scope_a"), dac.DeterministicApiCache(scope="g0_scope_b")
    sc1.set("/only_a", 200, "A")
    sc2_miss = sc2.get("/only_a")
    sc1.close()
    sc2.close()
    cli_outs = list(map(lambda av: call_script_main_captured(dac, av)[0], (["--scope", "g0_scope_a", "--stats"], ["--scope", "g0_scope_a", "--health"], ["--scope", "g0_scope_a", "--clear"], ["--scope", "g0_scope_a", "--force-refresh"], ["--scope", "g0_scope_a"])))
    os.environ.pop("NK_FORCE_NETWORK_REFRESH", None)
    assert (sc2_miss, sc1.db_path != sc2.db_path, cli_outs) == (None, True, [0, 0, 0, 0, 0])


@pytest.mark.integration
def test_g0_hsr_snapshot_create_rollback_fitness_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-007][C-009] Copre healing_snapshot_rollback (create/rollback/fitness/CLI) e ledger_lock_io."""
    from _internal.nk_common import ledger_lock_io as lli
    hsr = load_nk_script_module("healing_snapshot_rollback")
    snap_dir, repo = tmp_path / "snaps", tmp_path / "repo_hsr"
    repo.mkdir()
    f_ex, f_new = repo / "ex.py", repo / "new.py"
    f_ex.write_text("V = 1\n", encoding="utf-8")

    mgr = hsr.HealingSnapshotManager(base_temp_dir=snap_dir, lane_id="la", repo_root=repo)
    sid = mgr.create_snapshot([f_ex, f_new])
    f_ex.write_text("V = 2\n", encoding="utf-8")
    f_new.write_text("NEW = 1\n", encoding="utf-8")
    assert mgr.rollback(sid) == {str(f_ex.resolve()): True, str(f_new.resolve()): True}
    assert (f_ex.read_text(encoding="utf-8"), not f_new.exists()) == ("V = 1\n", True)
    mgr.cleanup()

    assert (mgr.evaluate_fitness(40, 0, 38, 0, 0).verdict, mgr.evaluate_fitness(39, 1, 38, 2, 1).verdict, mgr.evaluate_fitness(38, 0, 38, 0, 0, allow_equivalent_green=True).verdict, mgr.evaluate_fitness(0, 0, 10, 0, 0).verdict) == (hsr.FitnessVerdict.PASSED, hsr.FitnessVerdict.IMPROVED, hsr.FitnessVerdict.REFACTOR_EQUIVALENT, hsr.FitnessVerdict.REGRESSION)
    mgr.manifest_path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError, match="Corrupt"):
        hsr.HealingSnapshotManager(base_temp_dir=snap_dir, lane_id="la", repo_root=repo)
    monkeypatch.setattr(hsr, "HealingSnapshotManager", lambda **kw: mgr if kw else hsr.HealingSnapshotManager(base_temp_dir=snap_dir, repo_root=repo))
    for argv, exp_txt in ((["hsr.py", "--create", str(f_ex)], "[SNAPSHOT-CREATED]"), (["hsr.py", "--rollback", "snap_missing"], "[SNAPSHOT-ROLLBACK-FAILED]"), (["hsr.py", "--cleanup"], "[SNAPSHOT-CLEANUP]")):
        monkeypatch.setattr(sys, "argv", argv)
        hsr.main()
        assert exp_txt in capsys.readouterr().out

    lp = tmp_path / "c.lock"
    lp.write_text("{bad", encoding="utf-8")
    os.utime(lp, (time.time() - 20.0, time.time() - 20.0))
    lk = lli.PIDFileLock(lp, stale_timeout_sec=1.0)
    assert lk.acquire(timeout_sec=0.5) is True
    lp.write_text(json.dumps({"pid": 1, "nonce": "other"}), encoding="utf-8")
    lk.release()

    with lli.LedgerMutexLock(lp):
        assert "ledger_locks" in str(lli._resolve_physical_lock_path(Path("G:/Il mio Drive/x.lock")))
    reap_p = lp.with_name(f".{lp.name}.reap")
    reap_p.write_text("1", encoding="utf-8")
    os.utime(reap_p, (time.time() - 20.0, time.time() - 20.0))
    lk._claim_stale_lock(os.getpid(), ())
    with monkeypatch.context() as mp:
        mp.setattr(lli.ctypes, "get_last_error", lambda: 0)
        mp.setattr(lli, "_active_kernel32", lambda: SimpleNamespace(OpenProcess=lambda *_a: 11, GetExitCodeProcess=lambda *_a: False, CloseHandle=lambda _h: True, GetLastError=lambda: 0))
        r_false = (lli.PIDFileLock._is_pid_alive(0), lli.PIDFileLock._is_pid_alive(123))
        mp.setattr(lli, "_active_kernel32", lambda: SimpleNamespace(OpenProcess=lambda *_a: 0, CloseHandle=lambda _h: True, GetLastError=lambda: lli.ERROR_ACCESS_DENIED))
        r_denied = lli.PIDFileLock._is_pid_alive(123)
        mp.setattr(lli.os, "name", "posix")
        mp.setattr(lli.os, "kill", lambda *_a: _raise_exc(OSError, "no"))
        r_pos = lli.PIDFileLock._is_pid_alive(123)
    assert (r_false, r_denied, r_pos) == ((False, False), True, False)


@pytest.mark.integration
def test_g0_preflight_checker_cleanup_wal_and_retention(tmp_path: Path) -> None:
    """[C-006][C-007] Copre preflight_health_check checker, cleanup_and_wal e CLI."""
    from _internal.preflight_health_check import checker as phc, cleanup_and_wal as cw

    ws = tmp_path / "phc_ws"
    (ws / ".wal").mkdir(parents=True)
    (ws / ".sandbox_tmp").mkdir()
    (ws / "nk_tracking" / "handoff" / "stashes").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "stashes" / "a.patch").write_text("diff", encoding="utf-8")
    (ws / "nk_tracking" / "handoff" / "stashes" / "keep.txt").write_text("k", encoding="utf-8")
    (ws / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (ws / "nk_tracking" / "reports_and_briefs" / "PROMPT_A_tmp.md").write_text("p", encoding="utf-8")
    (ws / "session_anchor.jsonl").write_text("{}", encoding="utf-8")
    stale_w = ws / ".wal" / "s1.wal"
    stale_w.write_text(json.dumps({"state": "PREPARED"}), encoding="utf-8")
    os.utime(stale_w, (time.time() - 120.0, time.time() - 120.0))
    (ws / ".wal" / "act.wal").write_text(json.dumps({"state": "PREPARED"}), encoding="utf-8")
    ok_w = ws / ".wal" / "ok.wal"
    ok_w.write_text(json.dumps({"state": "PREPARED"}) + "\n" + json.dumps({"state": "COMMITTED"}) + "\n", encoding="utf-8")
    os.utime(ok_w, (time.time() - 120.0, time.time() - 120.0))
    assert (cw.is_committed_wal(ok_w), cw.is_committed_wal(stale_w), cw.is_committed_wal(ws / ".wal" / "missing.wal")) == (True, False, False)

    chk = phc.PreflightHealthChecker(workspace_root=ws)
    res_ro = chk.run_full_check(auto_fix=False)
    for i in range(5):
        p_ib = ws / "nk_tracking" / "reports_and_briefs" / f"IB-2026010{i}-A.md"
        p_ib.write_text("r", encoding="utf-8")
        os.utime(p_ib, (1000.0 + i, 1000.0 + i))
    (ws / "nk_tracking" / "old.bak").write_text("b", encoding="utf-8")
    chk.anchor_file.parent.mkdir(parents=True, exist_ok=True)
    chk.anchor_file.write_text("{bad\n", encoding="utf-8")
    anc_bad = cw.check_ssot_anchor(chk, auto_fix=False)
    chk.anchor_file.write_text('{"a":1}\n{"a":1}\n{bad\n', encoding="utf-8")
    res_fix = chk.run_full_check(auto_fix=True)
    ret_after = chk._check_report_retention(auto_fix=True, max_per_target=3)
    phc_cli = load_nk_script_module("preflight_health_check")
    rc_cli, out_cli, _ = call_script_main_captured(phc_cli, ["--root", str(ws), "--check-only"])
    cli_d = json.loads(out_cli)
    for got, exp in (
        ((res_ro["status"], res_ro["checks"]["wal_hygiene"]["stale_wals_detected"], res_ro["checks"]["report_retention"]["passed"]), ("FAIL", 1, False)),
        ((anc_bad["passed"], res_fix["checks"]["ssot_anchor"]["passed"], res_fix["checks"]["wal_hygiene"]["quarantined_count"]), (False, True, 1)),
        ((not (ws / ".sandbox_tmp").exists(), not (ws / "nk_tracking" / "old.bak").exists(), (ws / "nk_tracking" / "handoff" / "stashes" / "keep.txt").is_file()), (True, True, True)),
        ((res_fix["checks"]["report_retention"]["pruned_count"] >= 2, ret_after["pruned_count"], rc_cli in (0, 1), "wal_hygiene" in cli_d["checks"]), (True, 0, True, True)),
    ):
        assert got == exp
    _exercise_checker_branches(ws, chk)


@pytest.mark.integration
def test_g0_somega_m10_deepcopy_and_m13_deselected() -> None:
    """[S-OMEGA] Copre M-10 deepcopy thresholds/config e M-13 deselected/skipped metrics."""
    from _internal.dast_sandbox_runner import e2e_pytest_helpers as ep
    from _internal.nk_common import thresholds as thr
    from _internal.tensor_rsi import config_loader as cl
    from _internal.win32_2pc_engine import delta_regate_helpers as drh

    t1 = thr.load_saturation_thresholds(workspace_root=WORKSPACE_ROOT)
    t1["profiles"]["generation"]["_probe_m10"] = -1
    t2 = thr.load_saturation_thresholds(workspace_root=WORKSPACE_ROOT)
    c1 = cl.load_tensor_v3_config(workspace_root=WORKSPACE_ROOT)
    c1["profiles"]["code_rsi"]["_probe_m10"] = 1
    c2 = cl.load_tensor_v3_config(workspace_root=WORKSPACE_ROOT)
    pm = ep._build_pytest_metrics(0, "2 passed, 1 deselected in 0.10s", "", 0.1)
    pm_allow1 = ep._build_pytest_metrics(0, "2 passed, 1 deselected in 0.10s", "", 0.1, max_allowed_deselected=1)
    pm_deny2 = ep._build_pytest_metrics(0, "2 passed, 2 deselected in 0.10s", "", 0.1, max_allowed_deselected=1)
    pm_par1 = ep._build_parallel_pytest_metrics({"rc": 0, "log_text": "683 passed, 1 deselected in 1.0s", "duration_s": 1.0}, Path("nonexistent.xml"), max_allowed_deselected=1)
    pm_sk = ep._build_parallel_pytest_metrics({"rc": 0, "log_text": "1 passed, 1 skipped in 0.1s", "duration_s": 0.1}, Path("nonexistent.xml"))
    inv_bad = drh._eval_fast_mode_invariants({"passed": 2, "failed": 0, "errors": 0, "skipped": 0, "deselected": 1}, True, True, 0)
    inv_ok = drh._eval_fast_mode_invariants({"passed": 2, "failed": 0, "errors": 0, "skipped": 0, "deselected": 1}, True, True, 0, allow_deselected=True)
    desel_exp = (
        ep._expected_builder_holdout_deselections("builder", ["tests/evals"]),
        ep._expected_builder_holdout_deselections("evaluator", ["tests/evals"]),
        ep._expected_builder_holdout_deselections("builder", []),
    )
    assert ("_probe_m10" not in t2["profiles"]["generation"], "_probe_m10" not in c2["profiles"]["code_rsi"]) == (True, True)
    assert (pm["passed"], pm["tests_deselected"], pm["tests_failed"], pm_sk["passed"], inv_bad[0], inv_ok[0]) == (False, 1, 0, False, False, True)
    assert (pm_allow1["passed"], pm_deny2["passed"], pm_par1["passed"], desel_exp) == (True, False, True, (1, 0, 0))


@pytest.mark.integration
def test_g0_c079_paths_stdlib_s_and_platform_runner_safe_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-079] Copre import -S pure stdlib di paths/paths_helpers e platform_runner safe_subprocess_run/main."""
    import subprocess
    import platform_runner as pr
    from _internal.nk_common import paths as p

    scripts_dir = str(Path(p.__file__).resolve().parents[2])
    rc_s = subprocess.run(
        [sys.executable, "-S", "-c", "import _internal.nk_common.paths, _internal.nk_common.paths_helpers"],
        env=dict(os.environ, PYTHONPATH=scripts_dir), capture_output=True, text=True, check=False,
    )
    assert rc_s.returncode == 0, rc_s.stderr

    pr._ensure_nk_common_paths()
    rc_ok, out_ok, _ = pr.safe_subprocess_run([sys.executable, "-c", "print('w2db_ok')"], cwd=tmp_path, timeout=5.0)
    rc_nf, _, err_nf = pr.safe_subprocess_run(["__missing_w2db_bin__"], cwd=tmp_path)
    monkeypatch.setattr(sys, "argv", ["platform_runner.py", "--cmd", f'"{sys.executable}" -c "print(42)"'])
    rc_cli = pr.main()
    assert (rc_ok, "w2db_ok" in out_ok, rc_nf, "[FILE_NOT_FOUND]" in err_nf, rc_cli, "42" in capsys.readouterr().out) == (0, True, 127, True, 0, True)
    monkeypatch.setattr(sys, "argv", ["platform_runner.py"])
    with pytest.raises(SystemExit):
        pr.main()
