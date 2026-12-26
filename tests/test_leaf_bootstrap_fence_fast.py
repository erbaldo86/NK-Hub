# -*- coding: utf-8 -*-
"""Unit tests for Wave 6A leaf helpers (ssot_anchor, worker_fence_pid, temp_gc_wal, baseline)."""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.fast

from _internal.nk_hook_gate.worker_fence_pid import (
    is_pid_alive,
    is_valid_owner_pid,
    parse_owner_pid,
    resolve_cli_owner_pid,
)
from _internal.nk_session_bootstrap.ssot_anchor import (
    _unlink_rogue_anchor_file,
    check_ssot_anchor,
)
from _internal.nk_session_bootstrap.temp_gc_wal import (
    gc_stale_temp_wal_buckets,
    try_gc_single_wal_bucket,
)
from _internal.nk_session_handoff.baseline_evidence import (
    build_pytest_artifact_candidates,
    extract_baseline_pair,
    extract_pass_rate_from_baseline,
    extract_passing_pytest_count,
    is_finite_number,
    is_nonbool_int,
    read_disk_baseline_fallback,
    try_read_live_pytest_artifact,
)


def _create_dir_reparse(link_path: Path, target_dir: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
        return
    link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_reparse(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


def _make_checker(root: Path) -> SimpleNamespace:
    return SimpleNamespace(
        workspace_root=root,
        anchor_file=root / "nk_tracking" / "anchor" / "session_anchor.jsonl",
    )


def test_ssot_anchor_missing_and_autofix(tmp_path: Path) -> None:
    checker = _make_checker(tmp_path)
    res_fail = check_ssot_anchor(checker, auto_fix=False)
    assert res_fail["passed"] is False
    assert any("missing" in d.lower() for d in res_fail["details"])

    res_fix = check_ssot_anchor(checker, auto_fix=True)
    assert res_fix["passed"] is True
    entry = json.loads(checker.anchor_file.read_text(encoding="utf-8").strip())
    assert entry["event"] == "PREFLIGHT_HEALTH_CHECK_INITIALIZED"

    res_ok = check_ssot_anchor(checker, auto_fix=False)
    assert (res_ok["passed"], res_ok["details"]) == (True, [])


def test_ssot_anchor_corrupted_and_sanitized(tmp_path: Path) -> None:
    checker = _make_checker(tmp_path)
    checker.anchor_file.parent.mkdir(parents=True, exist_ok=True)
    valid_line = json.dumps({"event": "OK", "seq": 1})
    checker.anchor_file.write_text(f"{valid_line}\n\n{valid_line}\nnot-json\n", encoding="utf-8")

    res_bad = check_ssot_anchor(checker, auto_fix=False)
    assert res_bad["passed"] is False
    assert any("corrupted" in d.lower() for d in res_bad["details"])

    res_san = check_ssot_anchor(checker, auto_fix=True)
    assert res_san["passed"] is True
    assert checker.anchor_file.read_text(encoding="utf-8").splitlines() == [valid_line]

    checker.anchor_file.write_text("{broken\n", encoding="utf-8")
    res_all_bad = check_ssot_anchor(checker, auto_fix=True)
    assert res_all_bad["passed"] is False


def test_ssot_anchor_rogue_and_unreadable(tmp_path: Path) -> None:
    checker = _make_checker(tmp_path)
    checker.anchor_file.parent.mkdir(parents=True, exist_ok=True)
    checker.anchor_file.write_text(json.dumps({"event": "OK"}) + "\n", encoding="utf-8")
    rogue = tmp_path / "session_anchor.jsonl"
    rogue.write_text("{}\n", encoding="utf-8")
    os.chmod(rogue, stat.S_IREAD)

    res_rogue = check_ssot_anchor(checker, auto_fix=False)
    assert res_rogue["passed"] is False
    assert any("rogue" in d.lower() for d in res_rogue["details"])

    res_clean = check_ssot_anchor(checker, auto_fix=True)
    assert (res_clean["passed"], rogue.exists(), _unlink_rogue_anchor_file(rogue)) == (
        True,
        False,
        True,
    )

    bad_checker = _make_checker(tmp_path / "unreadable")
    bad_checker.anchor_file.mkdir(parents=True, exist_ok=True)
    assert check_ssot_anchor(bad_checker, auto_fix=False)["passed"] is False


def test_ssot_anchor_rejects_rogue_reparse_fail_closed(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    target = tmp_path / "target_dir"
    ws.mkdir()
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("safe", encoding="utf-8")
    checker = _make_checker(ws)
    checker.anchor_file.parent.mkdir(parents=True, exist_ok=True)
    checker.anchor_file.write_text(json.dumps({"event": "OK"}) + "\n", encoding="utf-8")
    rogue_link = ws / "session_anchor.jsonl"
    _create_dir_reparse(rogue_link, target)
    try:
        assert _unlink_rogue_anchor_file(rogue_link) is False
        res = check_ssot_anchor(checker, auto_fix=True)
        assert res["passed"] is False
        assert any("failed to remove rogue" in d.lower() for d in res["details"])
        assert marker.is_file()
    finally:
        _remove_dir_reparse(rogue_link)


def test_worker_fence_pid_validity() -> None:
    valid_cases = [os.getpid(), 1, 0x7FFFFFFF]
    invalid_cases = [0, -5, True, False, "123", 0x80000000]
    assert [is_valid_owner_pid(v) for v in valid_cases] == [True, True, True]
    assert [is_valid_owner_pid(v) for v in invalid_cases] == [False] * len(invalid_cases)


def test_worker_fence_pid_liveness_and_parsing() -> None:
    assert (is_pid_alive(os.getpid()), is_pid_alive(0), is_pid_alive(True)) == (True, False, False)
    assert is_pid_alive(2_147_483_000) is False
    assert (parse_owner_pid(None), parse_owner_pid(None, default_pid=42)) == (os.getpid(), 42)
    assert (parse_owner_pid(None, default_pid=0), parse_owner_pid(True)) == (None, None)
    assert (resolve_cli_owner_pid(77), is_valid_owner_pid(resolve_cli_owner_pid())) == (77, True)


def _seed_wal_buckets(tmp_path: Path, old_ts: float) -> dict[str, Path]:
    wal_root = tmp_path / "nk_2pc_wal"
    wal_root.mkdir()
    buckets: dict[str, Path] = {}
    for name in ("bucket_empty", "bucket_stale", "bucket_prot", "bucket_keep"):
        bp = wal_root / name
        bp.mkdir()
        buckets[name] = bp
    wal_f = buckets["bucket_stale"] / "tx_001.wal"
    wal_f.write_text(json.dumps({"state": "COMMITTED"}) + "\n", encoding="utf-8")
    os.utime(wal_f, (old_ts, old_ts))
    keep_f = buckets["bucket_keep"] / "notes.txt"
    keep_f.write_text("keep", encoding="utf-8")
    os.utime(keep_f, (old_ts, old_ts))
    for bp in buckets.values():
        os.utime(bp, (old_ts, old_ts))
    return buckets


def test_temp_gc_wal_missing_and_dry_run(tmp_path: Path) -> None:
    now = time.time()
    cutoff_ts = now - 600.0
    assert gc_stale_temp_wal_buckets(tmp_path, cutoff_ts, set(), max_items=10) == []
    assert try_gc_single_wal_bucket(tmp_path / "missing_dir", cutoff_ts) is False

    buckets = _seed_wal_buckets(tmp_path, now - 7200.0)
    dry_hits = gc_stale_temp_wal_buckets(
        tmp_path, cutoff_ts, {"bucket_prot"}, max_items=10, dry_run=True
    )
    assert set(dry_hits) == {"bucket_empty", "bucket_stale"}
    assert (buckets["bucket_empty"].exists(), buckets["bucket_stale"].exists()) == (True, True)


def test_temp_gc_wal_reparse_root_and_bucket_guards(tmp_path: Path) -> None:
    now = time.time()
    cutoff_ts = now - 600.0
    real_target = tmp_path / "real_wal_target"
    real_target.mkdir()
    stale_child = real_target / "stale_inside"
    stale_child.mkdir()
    os.utime(stale_child, (now - 7200.0, now - 7200.0))

    fake_tmp = tmp_path / "fake_tmp"
    fake_tmp.mkdir()
    wal_link = fake_tmp / "nk_2pc_wal"
    _create_dir_reparse(wal_link, real_target)
    try:
        assert gc_stale_temp_wal_buckets(fake_tmp, cutoff_ts, set(), max_items=10) == []
        assert try_gc_single_wal_bucket(wal_link, cutoff_ts) is False
        assert stale_child.is_dir()
    finally:
        _remove_dir_reparse(wal_link)


def test_temp_gc_wal_budget_deadline_and_prune(tmp_path: Path) -> None:
    now = time.time()
    cutoff_ts = now - 600.0
    buckets = _seed_wal_buckets(tmp_path, now - 7200.0)

    trunc_deadline = [0, 0]
    res_dl = gc_stale_temp_wal_buckets(
        tmp_path, cutoff_ts, {"bucket_prot"}, max_items=10, deadline=0.0, trunc_acc=trunc_deadline
    )
    assert (res_dl, trunc_deadline[0]) == ([], 1)

    trunc_cap = [0, 0]
    removed_1 = gc_stale_temp_wal_buckets(
        tmp_path, cutoff_ts, {"bucket_prot"}, max_items=1, trunc_acc=trunc_cap
    )
    assert (len(removed_1), trunc_cap[0]) == (1, 1)

    removed_2 = gc_stale_temp_wal_buckets(tmp_path, cutoff_ts, {"bucket_prot"}, max_items=10)
    assert set(removed_1 + removed_2) == {"bucket_empty", "bucket_stale"}
    assert (
        buckets["bucket_empty"].exists(),
        buckets["bucket_stale"].exists(),
        buckets["bucket_prot"].exists(),
        buckets["bucket_keep"].exists(),
    ) == (False, False, True, True)


def test_baseline_evidence_number_and_pair_parsers() -> None:
    assert [is_finite_number(x) for x in (10, 3.5, True, float("inf"), "10")] == [
        True,
        True,
        False,
        False,
        False,
    ]
    assert (is_nonbool_int(5), is_nonbool_int(False)) == (True, False)
    rates = [
        extract_pass_rate_from_baseline({"unit_tests_pass_pct": {"value": 98.5}}, {}),
        extract_pass_rate_from_baseline({"unit_tests_pass_pct": 99.0}, {}),
        extract_pass_rate_from_baseline({}, {"pass_rate_pct": 97.0}),
        extract_pass_rate_from_baseline({}, {"pass_rate": "bad"}),
    ]
    assert rates == [98.5, 99.0, 97.0, 100.0]
    assert (
        extract_baseline_pair({}),
        extract_baseline_pair({"total_tests": -5}),
        extract_baseline_pair({"total_tests": "bad"}),
    ) == ((None, 100.0), (None, 100.0), (None, 100.0))
    assert (
        extract_baseline_pair({"metrics": {"unit_tests_total": {"value": 500}}}),
        extract_baseline_pair({"total_tests": 250, "pass_rate": 95.0}),
    ) == ((500, 100.0), (250, 95.0))


def test_baseline_evidence_artifacts_and_mtime_boundaries(tmp_path: Path) -> None:
    cands, shared = build_pytest_artifact_candidates(tmp_path, tmp_path / "sess")
    cands_no_sess, _ = build_pytest_artifact_candidates(tmp_path, None)
    assert (len(cands), len(shared), len(cands_no_sess)) == (6, 2, 3)

    valid_art = {
        "mirror_dir": "/x/NK_Hub",
        "exit_code": 0,
        "passed": 1200,
        "failed": 0,
        "errors": 0,
        "success": True,
    }
    bad_arts = [
        {"mirror_dir": "/x/Other"},
        "not-a-dict",
        {**valid_art, "exit_code": 1},
        {**valid_art, "passed": 0},
        {**valid_art, "failed": 1},
        {**valid_art, "errors": 1},
        {**valid_art, "success": False},
    ]
    assert extract_passing_pytest_count(valid_art, "NK_Hub") == 1200
    assert all(extract_passing_pytest_count(a, "NK_Hub") is None for a in bad_arts)

    art_file = tmp_path / "pytest_iso_last.json"
    art_file.write_text(json.dumps(valid_art), encoding="utf-8")
    mtime_ns = art_file.stat().st_mtime_ns
    assert (
        try_read_live_pytest_artifact(art_file, False, 0, "NK_Hub"),
        try_read_live_pytest_artifact(art_file, True, 0, "NK_Hub"),
        try_read_live_pytest_artifact(art_file, True, -1, "NK_Hub"),
        try_read_live_pytest_artifact(art_file, True, mtime_ns, "NK_Hub"),
        try_read_live_pytest_artifact(art_file, True, mtime_ns - 10_000_000_000, "NK_Hub"),
        try_read_live_pytest_artifact(art_file, True, mtime_ns + 10_000_000_000, "NK_Hub"),
    ) == (1200, None, None, 1200, 1200, None)
    art_file.write_text("{bad-json", encoding="utf-8")
    assert try_read_live_pytest_artifact(art_file, False, 0, "NK_Hub") is None


def test_baseline_evidence_read_disk_fallback(tmp_path: Path) -> None:
    assert read_disk_baseline_fallback(tmp_path) is None
    prod_bl = tmp_path / "nk_tracking" / "quality_baseline.json"
    prod_bl.parent.mkdir(parents=True)
    prod_bl.write_text(json.dumps({"total_tests": 100, "pass_rate_pct": 100.0}), encoding="utf-8")
    assert read_disk_baseline_fallback(tmp_path) == (100, 100.0)

    stg_bl = tmp_path / ".staging" / "nk_tracking" / "quality_baseline.json"
    stg_bl.parent.mkdir(parents=True)
    stg_bl.write_text("{corrupt", encoding="utf-8")
    assert read_disk_baseline_fallback(tmp_path) == (100, 100.0)

    stg_bl.write_text(json.dumps({"total_tests": 200, "pass_rate_pct": 100.0}), encoding="utf-8")
    assert read_disk_baseline_fallback(tmp_path) == (200, 100.0)
