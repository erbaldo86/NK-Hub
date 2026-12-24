# -*- coding: utf-8 -*-
"""Domain suite: Platform runner, NVMe mirror audits exclude, parallel shards, cov_combine, holdout target."""
from __future__ import annotations

import inspect
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common import cov_combine, nvme_base_cache, pytest_parallel
from _internal.platform_runner import (
    _PREVIEW_MIRROR_PREFIXES,
    _is_preview_temp_mirror,
    _resolve_grid_isolated_targets,
    _resolve_preview_and_cov_opts,
    _temp_relative_parts,
    is_holdout_target,
    run_pytest_isolated_with_cache,
)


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


@pytest.mark.fast
def test_preview_temp_mirror_ap_preview_prefix_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _PREVIEW_MIRROR_PREFIXES == ("nk_ap_preview_", "nk_preview_", "ap_preview_")
    # R1-B-01: isolate from LOCALAPPDATA fallback (Linux CI parity) and use active conftest temp root
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    temp_root = Path(tempfile.gettempdir())
    args = SimpleNamespace(cov_json_out=None, skip_mirror=False)

    # Positive & parity: all three prefixes (plus uppercase AP_PREVIEW_) inside active TEMP
    for name in ("nk_ap_preview_abc123", "nk_preview_abc123", "ap_preview_abc123", "AP_PREVIEW_xyz"):
        ws = temp_root / name
        ws.mkdir()
        assert _is_preview_temp_mirror(ws) is True
        assert _resolve_preview_and_cov_opts(args, ws, apply_overlay=False, lane_id=None) == (None, True, True)

    # Positive: nested repo child and relative Path('.') inside an ap_preview_ mirror
    nested_child = temp_root / "ap_preview_abc123" / "NK_Hub"
    nested_child.mkdir()
    assert _is_preview_temp_mirror(nested_child) is True
    monkeypatch.chdir(nested_child)
    assert _is_preview_temp_mirror(Path(".")) is True

    # Negative: prefix mismatch, missing underscore, empty suffix, traversal escape, cloud mount
    for bad_name in ("my_ap_preview_abc", "ap_previewabc", "ap_preview_"):
        bad_ws = temp_root / bad_name
        bad_ws.mkdir()
        assert _is_preview_temp_mirror(bad_ws) is False
        assert _resolve_preview_and_cov_opts(args, bad_ws, apply_overlay=False, lane_id=None) == (None, False, False)
    traversal = Path(os.path.join(str(temp_root), "ap_preview_fake", os.pardir, "other_workspace"))
    assert _is_preview_temp_mirror(traversal) is False
    cloud_ws = temp_root / "OneDrive" / "ap_preview_abc123"
    assert _is_preview_temp_mirror(cloud_ws) is False

    # Negative: ap_preview_abc outside active TEMP
    outside = Path(tmp_path.anchor) / "nk_non_temp_root_9f3a" / "ap_preview_abc"
    assert _temp_relative_parts(outside) == ()
    assert _is_preview_temp_mirror(outside) is False
    assert _resolve_preview_and_cov_opts(args, outside, apply_overlay=False, lane_id=None) == (None, False, False)

    # Negative: ap_preview_abc inside TEMP when lane_id or apply_overlay is active
    valid_ws = temp_root / "ap_preview_abc"
    valid_ws.mkdir()
    assert _is_preview_temp_mirror(valid_ws) is True
    assert _resolve_preview_and_cov_opts(args, valid_ws, apply_overlay=True, lane_id=None) == (None, False, False)
    assert _resolve_preview_and_cov_opts(args, valid_ws, apply_overlay=False, lane_id="lane_1") == (None, False, False)
    assert _resolve_preview_and_cov_opts(args, valid_ws, apply_overlay=True, lane_id="lane_1") == (None, False, False)

    # Positive: run_pytest_isolated_with_cache forwards skip_mirror=True for ap_preview_ mirror
    captured: dict[str, object] = {}
    def _stub_run(**kw: object) -> dict[str, object]:
        captured.update(kw)
        return {"exit_code": 0, "success": True}
    run_args = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, cov_json_out=None, skip_mirror=False, use_evidence_cache=True, no_cache=False, verify_holdout=False)
    res = run_pytest_isolated_with_cache(run_args, valid_ws, ("tests",), (), _stub_run)
    assert res["exit_code"] == 0 and captured.get("skip_mirror") is True

    # R2-A-03: ancestor above deeper TEMP must NOT match normal TEMP dirs (kills max->min, max->[0], env-scan drop)
    outer_subtmp = temp_root / "ap_preview_outer" / "subtmp"
    normal_ws = outer_subtmp / "normal_ws"
    normal_ws.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(outer_subtmp))
    monkeypatch.delenv("TMP", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    assert _is_preview_temp_mirror(normal_ws) is False

    # Positive: LOCALAPPDATA/Temp fallback recognizes ap_preview_ mirror when LOCALAPPDATA is set
    la_home = tmp_path / "la_home"
    la_ws = la_home / "Temp" / "ap_preview_la1"
    la_ws.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(la_home))
    assert _is_preview_temp_mirror(la_ws) is True
