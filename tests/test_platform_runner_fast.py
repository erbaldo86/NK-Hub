# -*- coding: utf-8 -*-
"""Domain suite: Platform runner, NVMe mirror audits exclude, parallel shards, cov_combine, holdout target."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common import cov_combine, nvme_base_cache, pytest_parallel
from _internal.platform_runner import _resolve_grid_isolated_targets, is_holdout_target


@pytest.mark.fast
def test_nvme_mirror_excludes_reports_audits_only(tmp_path: Path) -> None:
    rep_dir = tmp_path / "nk_tracking" / "reports_and_briefs"
    other_dir = tmp_path / "other"
    assert nvme_base_cache._is_mirror_ignored_name("audits", rep_dir, in_trk=True) is True
    assert nvme_base_cache._is_mirror_ignored_name("audits", other_dir, in_trk=False) is False
    assert nvme_base_cache._is_mirror_ignored_name("sessions", tmp_path / "nk_tracking", in_trk=True) is True


@pytest.mark.fast
def test_pytest_parallel_canonical_repo_key() -> None:
    k1 = pytest_parallel._resolve_eff_repo_key("mirror_abc123", Path("C:/tmp/mirror_abc123/NK_Hub"))
    k2 = pytest_parallel._resolve_eff_repo_key("mirror_xyz999", Path("C:/tmp/mirror_xyz999/NK_Hub"))
    assert k1 == "NK_Hub" and k2 == "NK_Hub"
    assert pytest_parallel._resolve_eff_repo_key("my_repo", Path("C:/tmp/mirror_abc")) == "my_repo"


@pytest.mark.fast
def test_cov_combine_accepts_include_lines_flag(tmp_path: Path) -> None:
    import inspect
    sig = inspect.signature(cov_combine.fast_combine_worker_coverage)
    assert "include_lines" in sig.parameters
    assert cov_combine.fast_combine_worker_coverage(tmp_path, tmp_path, tmp_path / "cov.json", include_lines=True) is False


@pytest.mark.fast
def test_holdout_target_distinguishes_evals_file_from_tests_dir(tmp_path: Path) -> None:
    (tmp_path / "tests" / "evals").mkdir(parents=True)
    (tmp_path / "tests" / "evals" / "skill_golden_eval_set.json").write_text("{}", encoding="utf-8")
    (tmp_path / "tests" / "test_sample_fast.py").write_text("def test_s(): assert True\n", encoding="utf-8")
    assert is_holdout_target(["tests/evals/x.py"]) is True
    assert is_holdout_target(["tests"], ws_root=tmp_path) is False


@pytest.mark.fast
def test_grid_tier_fallback_without_manifest(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_g0_p0_fast.py").write_text("def test_p(): assert True\n", encoding="utf-8")
    (tmp_path / "tests" / "test_dom_fast.py").write_text("def test_d(): assert True\n", encoding="utf-8")
    args = SimpleNamespace(external_app=False, full_grid=False, grid_tier="T1", changed=["tests/test_dom_fast.py"], lane_id=None, overlay_staging=False, targets=["tests"])
    targets, plan = _resolve_grid_isolated_targets(args, tmp_path, ())
    assert "tests/test_g0_p0_fast.py" in targets and "tests/test_dom_fast.py" in targets
    assert plan is not None and plan["mode"] == "leancore_fallback"
