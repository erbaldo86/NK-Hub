# -*- coding: utf-8 -*-
"""
Suite stress Grid G1 Zero-Mock per co-swap Tier-C TokenBroker + snapshot restore NVMe.
Modulo: tests/stress/test_g1_stress.py (C-073).
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.stress, pytest.mark.grid_g1]


@pytest.mark.stress
def test_g1_somega_tier_c_broker_coswap_and_snapshot_restore_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] E2E reale Tier-C TokenBroker: co-swap atomico 3-lock + HMAC EX-06 + restore snapshot NVMe."""
    from _internal.nk_common.session_grant_store import verify_session_grant
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker
    from _internal.win32_2pc_engine.lock_refreeze import list_rollback_snapshots, restore_durable_rollback_snapshot
    try:
        from test_g1_integration import _assert_locks_zero_drift, _setup_tier_c_e2e_repo, _stage_and_sign_tier_c_lane
    except ImportError:
        from tests.test_g1_integration import _assert_locks_zero_drift, _setup_tier_c_e2e_repo, _stage_and_sign_tier_c_lane

    repo, keys = _setup_tier_c_e2e_repo(tmp_path, monkeypatch, "tc_e2e")
    ctx = _stage_and_sign_tier_c_lane(repo, "lane_tc_e2e", "cid_tc_e2e", keys, tmp_path)
    res = TokenBroker.evaluate_and_promote(
        repo, "cid_tc_e2e", lane_id="lane_tc_e2e", milestone="TC-E2E", dast_report=ctx["dast"], rsi_report=ctx["rsi"],
        dry_run=False, grant_key_path=keys["grant"], gov_key_path=keys["gov"], report_key_path=keys["rep"],
    )
    gr = verify_session_grant(repo, "cid_tc_e2e", key_path=keys["grant"])
    assert (res["status"], res["tier"], gr["used_promotions"]) == ("OK", "TIER_C", 1), res.get("reason")
    assert ((repo / "scripts" / "mod_a.py").read_text(encoding="utf-8"), "assert 2 == 2" in (repo / "tests" / "test_a.py").read_text(encoding="utf-8")) == ("MOD_A = 2\n", True)
    _assert_locks_zero_drift(repo, keys["gov"])

    snaps = list_rollback_snapshots(repo)
    assert len(snaps) >= 1
    rb = restore_durable_rollback_snapshot(repo, snaps[0]["batch_id"], key_path=keys["gov"])
    assert (rb["restored"], (repo / "scripts" / "mod_a.py").read_text(encoding="utf-8"), "assert 1 == 1" in (repo / "tests" / "test_a.py").read_text(encoding="utf-8")) == (True, "MOD_A = 1\n", True)
    _assert_locks_zero_drift(repo, keys["gov"])
