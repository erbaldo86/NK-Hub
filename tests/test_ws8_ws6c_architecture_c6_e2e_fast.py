from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from _internal.dast_sandbox_runner.e2e_and_audit import _attach_extra_and_compute_overall
from _internal.dast_sandbox_runner.playwright_c6_runner import run_playwright_c6_probe
from _internal.dast_sandbox_runner.sandbox_fs import configure_playwright_c6_context
from _internal.nk_common import DEFAULT_MILESTONE_ID, host_adapter
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_session_handoff.registry_core import NKRegistryIndexer
from _internal.nk_session_handoff.registry_taxonomy import collect_internal_integrity_index
from _internal.sbfl_pytest_bridge import CoverageRecord
from _internal.sbfl_pytest_bridge.bridge_core import SBFLPytestBridge, _build_cli_parser
from _internal.sbfl_pytest_bridge.matrix_engine import (
    compute_ast_def_use_weights,
    rank_bridge_coverage,
)
from _internal.win32_2pc_engine.constants import _replace_with_retry
from fakes.sovereign_fakes import (
    FakeClock,
    FakeHostEnv,
    FakeKernel32,
    FakeMutationWorkerPool,
    FakePlaywrightContext,
    FakePlaywrightFactory,
    FakeProcessBus,
    FakePsutil,
    FakeSBFLBridge,
    FakeStdioHarness,
    FakeSubprocessResult,
)

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.fast
def test_playwright_c6_unverified_and_tool_missing() -> None:
    r1 = run_playwright_c6_probe("")
    assert r1["status"] == "UNVERIFIED"
    assert r1["executed"] is False
    assert r1["passed"] is None
    assert r1["reason"] == "no_target_url"

    missing = FakePlaywrightFactory(launch_error=FileNotFoundError("Executable doesn't exist"))
    r2 = run_playwright_c6_probe("http://127.0.0.1:19100/", playwright_factory=missing)
    assert r2["status"] == "TOOL_MISSING"
    assert r2["executed"] is False
    assert r2["passed"] is None


@pytest.mark.fast
def test_playwright_c6_triple_lock_fail_and_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    ok_factory = FakePlaywrightFactory()
    pass_res = run_playwright_c6_probe(
        "http://127.0.0.1:19100/",
        leased_port=19100,
        playwright_factory=ok_factory,
    )
    assert pass_res["status"] == "PASS"
    assert pass_res["executed"] is True
    assert pass_res["passed"] is True
    assert pass_res["service_workers"] == "block"
    assert len(ok_factory.contexts) == 1

    ctx = FakePlaywrightContext()
    monkeypatch.setenv("NK_E2E_INTERACTIVE_OPTIN", "1")
    with pytest.raises(PermissionError):
        configure_playwright_c6_context(ctx, 19100, conv_id="c1", grant=None, port_lease_ok=False)

    fail_res = run_playwright_c6_probe(
        "http://127.0.0.1:19100/",
        leased_port=19100,
        conv_id="c1",
        playwright_factory=FakePlaywrightFactory(),
    )
    assert fail_res["status"] == "FAIL"
    assert fail_res["executed"] is True
    assert fail_res["passed"] is False


@pytest.mark.fast
def test_e2e_audit_browser_e2e_unverified_honest() -> None:
    report = {"probes": []}
    extra = {
        "frontend": {"status": "PASS", "passed": True, "executed": True},
        "appsec": {"status": "PASS", "passed": True, "executed": True},
        "browser_e2e": {"status": "UNVERIFIED", "passed": None, "executed": False},
    }
    ok = _attach_extra_and_compute_overall(
        report,
        extra,
        {"passed": True},
        {"passed": True},
        {"passed": True},
        True,
    )
    assert ok is True
    assert "browser_e2e" in report["unverified_probes"]
    assert report["browser_e2e"]["passed"] is None


@pytest.mark.fast
def test_host_adapter_dynamic_env_and_milestone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DEFAULT_MILESTONE_ID == "NK-HUB-1.0.0-UNIFIED-RELEASE"
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("NK_HOST_CONFIG_DIR", str(cfg))

    assert host_adapter.resolve_host_global_config_dir() == (cfg / "config").resolve()
    assert host_adapter.resolve_host_teamwork_dir() == (cfg / "antigravity" / "scratch" / "teamwork").resolve()
    tpath = host_adapter.resolve_host_transcript_path("conv_42", prefer_full=True)
    expected_logs = cfg / "antigravity" / "brain" / "conv_42" / ".system_generated" / "logs"
    assert tpath == expected_logs / host_adapter.HOST_TRANSCRIPT_FILENAME
    (expected_logs).mkdir(parents=True)
    full_file = expected_logs / host_adapter.HOST_TRANSCRIPT_FULL_FILENAME
    full_file.write_text("{}\n", encoding="utf-8")
    assert host_adapter.resolve_host_transcript_path("conv_42", prefer_full=True) == full_file
    assert host_adapter.extract_termination_reason({"termination_reason": "MAX_TURNS"}) == "MAX_TURNS"


@pytest.mark.fast
def test_boot_facade_lane_staged_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prod_scripts = tmp_path / "scripts"
    lane_scripts = tmp_path / ".staging" / "lanes" / "l1" / "scripts"
    nkc_dir = prod_scripts / "_internal" / "nk_common"
    nkc_dir.mkdir(parents=True)
    lane_scripts.mkdir(parents=True)

    (prod_scripts / "_boot.py").write_text(
        "CALLS = []\n"
        "def resolve_prod_scripts_dir(p):\n"
        "    return p, str(__file__), True\n"
        "def boot_facade(facade_file, *, pkg=''):\n"
        "    CALLS.append(pkg)\n"
        "    return pkg\n",
        encoding="utf-8",
    )
    (prod_scripts / "_internal" / "__init__.py").write_text("", encoding="utf-8")
    (nkc_dir / "__init__.py").write_text(
        "def make_lazy_getattr(*a, **kw):\n"
        "    return lambda name: None\n"
        "def run_main_cli(*a, **kw):\n"
        "    return 0\n",
        encoding="utf-8",
    )
    src = (REPO_ROOT / "scripts" / "vibe_sprint_router.py").read_text(encoding="utf-8")
    staged = lane_scripts / "vibe_sprint_router.py"
    staged.write_text(src, encoding="utf-8")

    monkeypatch.delitem(sys.modules, "_boot", raising=False)
    spec = importlib.util.spec_from_file_location("staged_vibe_test", staged)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert sys.modules["_boot"].CALLS == ["vibe_sprint_router"]


@pytest.mark.fast
def test_sbfl_tri_pass_filters_flaky(tmp_path: Path) -> None:
    assert _build_cli_parser().parse_args(["--tri-pass"]).tri_pass is True
    bridge = SBFLPytestBridge(cwd=tmp_path)
    bridge._active_mirror_dir = tmp_path
    out_p1 = "tests/t.py::test_solid FAILED\ntests/t.py::test_flaky FAILED\n"
    out_p2 = "tests/t.py::test_solid FAILED\ntests/t.py::test_flaky PASSED\n"
    out_p3 = "tests/t.py::test_solid FAILED\ntests/t.py::test_flaky PASSED\n"
    bus = FakeProcessBus(
        [
            FakeSubprocessResult(returncode=1, stdout=out_p1, stderr=""),
            FakeSubprocessResult(returncode=1, stdout=out_p2, stderr=""),
            FakeSubprocessResult(returncode=1, stdout=out_p3, stderr=""),
        ]
    )

    def _run_tuple(**kwargs: object) -> tuple[int, str, str]:
        res = bus(**kwargs)
        return res.returncode, res.stdout, res.stderr

    summary, _ = bridge.run_and_diagnose(
        "pytest tests/t.py",
        collect_pass_coverage=False,
        tri_pass=True,
        run_sub_fn=_run_tuple,
    )
    assert bridge.last_flaky_filtered_count >= 1
    assert any("test_flaky" in tid for tid in bridge.last_flaky_test_ids)
    assert "tests/t.py::test_solid" in summary.failed_test_names


@pytest.mark.fast
def test_sbfl_ast_def_use_weights_changes_calibrated_ochiai(tmp_path: Path) -> None:
    src = "def fn(a):\n    x = a + 1\n    y = 2\n    return x + y\n"
    (tmp_path / "mod_a.py").write_text(src, encoding="utf-8")
    records = [
        CoverageRecord(test_id="t_fail", passed=False, executed_statements=["mod_a.py:2", "mod_a.py:4"]),
        CoverageRecord(test_id="t_pass", passed=True, executed_statements=["mod_a.py:2"]),
    ]
    weights = compute_ast_def_use_weights(
        records,
        search_roots=[tmp_path],
        preferred_locations=[("mod_a.py", 4)],
    )
    assert weights["mod_a.py:2"] > 0.0
    assert weights["mod_a.py:4"] > 0.0
    _, ranked, _ = rank_bridge_coverage(
        records,
        search_roots=[tmp_path],
        preferred_locations=[("mod_a.py", 4)],
    )
    def_score = next(s for s in ranked if s.statement == "mod_a.py:2")
    assert def_score.calibrated_ochiai != def_score.ochiai


@pytest.mark.fast
def test_registry_sync_excludes_tests_while_default_includes_tests(tmp_path: Path) -> None:
    (tmp_path / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts" / "_internal" / "pkg" / "sample_mod.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_sample_tool.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")

    default_idx = collect_internal_integrity_index(tmp_path, tmp_path / ".staging")
    assert "tests/test_sample_tool.py" in default_idx["files"]
    assert "scripts/_internal/pkg/sample_mod.py" in default_idx["files"]

    indexer = NKRegistryIndexer(tmp_path, global_config_dir=tmp_path / "host_cfg")
    indexer.sync()
    written = json.loads((tmp_path / "nk_tracking" / "internal_integrity_index.json").read_text(encoding="utf-8"))
    assert "scripts/_internal/pkg/sample_mod.py" in written["files"]
    assert not any(k.startswith("tests/") for k in written["files"])


@pytest.mark.fast
def test_conftest_isolation_defaults() -> None:
    assert "NK_TEST_EX06_ROOT" not in os.environ
    assert "NK_COMMIT_TRAIN_HMAC_KEY_PATH" in os.environ
    assert "NK_GIT_PUSH_LEDGER_PATH" in os.environ


@pytest.mark.fast
def test_conftest_isolated_ex06_root_fixture(isolated_ex06_root: Path) -> None:
    assert os.environ["NK_TEST_EX06_ROOT"] == str(isolated_ex06_root)
    assert isolated_ex06_root.is_dir()


@pytest.mark.fast
def test_wave3b_fakes_and_di_seams() -> None:
    clk = FakeClock(100.0)
    assert clk.advance(5.5) == 105.5
    env = FakeHostEnv({"XDG_DATA_HOME": "/var/opt/nk_xdg"})
    assert str(resolve_local_appdata_dir(env=env, platform_name="posix")).endswith("nk_xdg")

    attempts = {"n": 0}
    sleeps: list[float] = []

    def _flaky_replace(src: str | Path, dst: str | Path) -> None:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise PermissionError("locked")

    _replace_with_retry("a", "b", replace_fn=_flaky_replace, sleep_fn=sleeps.append)
    assert attempts["n"] == 2
    assert len(sleeps) == 1

    stdio = FakeStdioHarness('{"jsonrpc": "2.0"}\n')
    assert "jsonrpc" in stdio.stdin.readline()
    k32 = FakeKernel32(pid_alive=True)
    assert k32.OpenProcess(0x1000, False, 123) == 123
    ps = FakePsutil(rss_by_pid={123: 2048}, listen_conns=[(19100, 123)])
    assert ps.Process(123).memory_info().rss == 2048
    assert ps.net_connections()[0].laddr.port == 19100
    assert FakeMutationWorkerPool().run_baseline()[0] == 0
    assert FakeSBFLBridge().run_and_diagnose(pytest_cmd="pytest") == (None, None)


@pytest.mark.fast
def test_ap_v22_empty_sarif_runs_unverified() -> None:
    """[C-097] Verifica che SARIF con runs=[] produca UNVERIFIED e non PASS."""
    import nk_verify_engine

    empty_audit = nk_verify_engine._sarif_doc_to_audit({"runs": []})
    assert empty_audit == {"executed_tools": [], "sarif_verified_density": 0.0, "truncated": False, "findings": []}
    assert nk_verify_engine._resolve_final_verdict([], empty_audit) == "UNVERIFIED"
