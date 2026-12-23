# -*- coding: utf-8 -*-
"""Domain suite: Platform runner, NVMe mirror audits exclude, parallel shards, cov_combine, holdout target."""
from __future__ import annotations

import inspect
import json
import sqlite3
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
    sig = inspect.signature(cov_combine.fast_combine_worker_coverage)
    assert "include_lines" in sig.parameters
    assert cov_combine.fast_combine_worker_coverage(tmp_path, tmp_path, tmp_path / "cov.json", include_lines=True) is False
    # Verify real worker .coverage sqlite merge with include_lines=True
    src_file = tmp_path / "scripts" / "demo_cov.py"
    src_file.parent.mkdir(parents=True)
    src_file.write_text("def f(x):\n    if x:\n        return 1\n    return 2\n", encoding="utf-8")
    for idx, line_no in ((1, 3), (2, 4)):
        db = tmp_path / f".coverage.w{idx}"
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE coverage_schema (version INTEGER)")
        con.execute("INSERT INTO coverage_schema VALUES (7)")
        con.execute("CREATE TABLE meta (key TEXT, value TEXT, UNIQUE (key))")
        con.execute("INSERT INTO meta VALUES ('has_arcs', '0')")
        con.execute("CREATE TABLE file (id INTEGER PRIMARY KEY, path TEXT UNIQUE)")
        con.execute("CREATE TABLE context (id INTEGER PRIMARY KEY, context TEXT UNIQUE)")
        con.execute("CREATE TABLE line_bits (file_id INTEGER, context_id INTEGER, numbits BLOB)")
        con.execute("CREATE TABLE arc (file_id INTEGER, context_id INTEGER, fromno INTEGER, tono INTEGER)")
        con.execute("CREATE TABLE tracer (file_id INTEGER PRIMARY KEY, tracer TEXT)")
        con.execute("INSERT INTO file (id, path) VALUES (1, ?)", (str(src_file),))
        con.execute("INSERT INTO context (id, context) VALUES (1, '')")
        bits = bytearray(2)
        bits[line_no // 8] |= 1 << (line_no % 8)
        con.execute("INSERT INTO line_bits VALUES (1, 1, ?)", (bytes(bits),))
        con.commit()
        con.close()
    cov_out = tmp_path / "merged_cov.json"
    ok = cov_combine.fast_combine_worker_coverage(tmp_path, tmp_path, cov_out, include_lines=True)
    assert ok is True
    assert cov_out.is_file()
    data = json.loads(cov_out.read_text(encoding="utf-8"))
    assert "totals" in data
    files_map = data.get("files") or {}
    assert len(files_map) == 1
    entry = next(iter(files_map.values()))
    assert {3, 4}.issubset(set(entry["executed_lines"]))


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
