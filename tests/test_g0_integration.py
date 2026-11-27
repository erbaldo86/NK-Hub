# -*- coding: utf-8 -*-
"""Test Grid G0 Integration L2 (C-008, C-010) con sottoprocessi reali e mirror NVMe."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import (
    WORKSPACE_ROOT,
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g0]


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
