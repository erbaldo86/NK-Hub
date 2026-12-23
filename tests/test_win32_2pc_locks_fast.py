# -*- coding: utf-8 -*-
"""Domain suite: Win32 2PC hooks canary, tier classifier, pinned_subset oracle_lock, governance_seal."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.dast_sandbox_runner.holdout_verify import _load_and_compare_lock_pair
from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256, verify_oracle_lock_manifest
from _internal.win32_2pc_engine.guards_ratchet import _prepare_preloaded_for_stg_v3
from _internal.win32_2pc_engine.hooks_canary_validator import _assert_hooks_json_preserves_pretooluse
from _internal.win32_2pc_engine.lock_refreeze import _apply_single_lock_refreeze, _is_pinned_subset_lock
from _internal.win32_2pc_engine.tier_classifier import TIER_C_EXACT


@pytest.mark.fast
def test_hooks_canary_allows_write_only_pretooluse() -> None:
    raw = (HUB_ROOT / ".agents/plugins/nk-gate/hooks.json").read_bytes()
    _assert_hooks_json_preserves_pretooluse([(None, ".agents/plugins/nk-gate/hooks.json", None, raw)], ())


@pytest.mark.fast
def test_deleted_files_json_not_in_tier_c() -> None:
    assert ".deleted_files.json" not in TIER_C_EXACT


@pytest.mark.fast
def test_oracle_lock_pinned_subset_ignores_unpinned_files(tmp_path: Path) -> None:
    tdir = tmp_path / "tests"
    tdir.mkdir()
    p0 = tdir / "test_g0_p0_fast.py"
    p0.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    fmap = {"test_g0_p0_fast.py": compute_lf_sha256(p0)}
    lf = tmp_path / "oracle_lock.json"
    lf.write_text(json.dumps({"mode": "pinned_subset", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    (tdir / "test_new_domain_fast.py").write_text("def test_new():\n    assert 1 == 1\n", encoding="utf-8")
    res = verify_oracle_lock_manifest(lf, tdir)
    assert res["passed"] is True and res["mismatches"] == []
    # HUB-SEC-006: governance_lock.json must NEVER honor mode=pinned_subset
    gov_lf = tmp_path / "governance_lock.json"
    gov_lf.write_text(json.dumps({"mode": "pinned_subset", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    assert _is_pinned_subset_lock(gov_lf) is False
    gov_res = verify_oracle_lock_manifest(gov_lf, tdir, require_hmac=False)
    assert gov_res["passed"] is False and any("added:test_new_domain_fast.py" in m for m in gov_res["mismatches"])
    # HUB-SEC-006: holdout_verify rejects mode downgrade between prod and sandbox
    sb_lf = tmp_path / "sb_oracle_lock.json"
    sb_lf.write_text(json.dumps({"mode": "strict", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    _, pair_errs = _load_and_compare_lock_pair("oracle_lock.json", lf, sb_lf)
    assert any("alterato in sandbox" in e for e in pair_errs)
    p0.write_text("def test_ok():\n    assert False\n", encoding="utf-8")
    res_bad = verify_oracle_lock_manifest(lf, tdir)
    assert res_bad["passed"] is False and any("modified:test_g0_p0_fast.py" in m for m in res_bad["mismatches"])


@pytest.mark.fast
def test_lock_refreeze_preserves_pinned_subset_and_guards_ratchet_v5(tmp_path: Path) -> None:
    # HUB-LOG-003: refreeze preserves pinned_subset mode and does not absorb unpinned tests
    (tmp_path / "tests").mkdir()
    (tmp_path / "nk_tracking").mkdir()
    p0 = tmp_path / "tests" / "test_g0_p0_fast.py"
    p0.write_text("def test_p(): assert True\n", encoding="utf-8")
    extra = tmp_path / "tests" / "test_extra_fast.py"
    extra.write_text("def test_e(): assert True\n", encoding="utf-8")
    fmap = {"test_g0_p0_fast.py": compute_lf_sha256(p0)}
    lf = tmp_path / "nk_tracking" / "oracle_lock.json"
    lf.write_text(json.dumps({"mode": "pinned_subset", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    _apply_single_lock_refreeze(tmp_path, "oracle_lock.json", lf, ["tests/test_extra_fast.py"], [])
    updated = json.loads(lf.read_text(encoding="utf-8"))
    assert updated.get("mode") == "pinned_subset"
    assert "test_extra_fast.py" not in updated["files"]
    # HUB-LOG-004: 4.x -> 5.0 bump must anchor comparison against dst_data metrics
    dst = {"schema_version": "4.3", "metrics": {"statement_coverage_pct": {"value": 95.0}}}
    stg = {"schema_version": "5.0", "metrics": {"statement_coverage_pct": {"value": 10.0}}}
    eff = _prepare_preloaded_for_stg_v3(dst, stg, 100.0)
    assert eff["schema_version"] == "5.0"
    assert eff["metrics"]["statement_coverage_pct"]["value"] == 95.0


@pytest.mark.fast
def test_live_oracle_and_holdout_locks_verified(tmp_path: Path) -> None:
    ol_path = HUB_ROOT / "nk_tracking/oracle_lock.json"
    hl_path = HUB_ROOT / "nk_tracking/oracle_lock_holdout.json"
    if ol_path.is_file() and hl_path.is_file():
        assert verify_oracle_lock_manifest(ol_path, HUB_ROOT / "tests")["passed"] is True
        assert verify_oracle_lock_manifest(hl_path, HUB_ROOT / "nk_tracking/oracle_holdout")["passed"] is True
        return
    # Inside stripped DAST shadow sandbox, verify manifest verification behavior on a synthetic lock.
    assert not ol_path.exists()
    tdir = tmp_path / "tests_sb"
    tdir.mkdir()
    sample = tdir / "test_sb.py"
    sample.write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
    fmap = {"test_sb.py": compute_lf_sha256(sample)}
    syn_lock = tmp_path / "oracle_lock.json"
    syn_lock.write_text(json.dumps({"target": "tests_sb", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    assert verify_oracle_lock_manifest(syn_lock, tdir)["passed"] is True


@pytest.mark.fast
def test_governance_seal_promoter_and_mutex_behavioral(tmp_path: Path) -> None:
    from _internal.nk_common.governance_seal import has_forbidden_inline_hmac, is_extra_governance_tcb_rel
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    from _internal.win32_2pc_engine.lock_refreeze import acquire_sorted_oracle_mutexes
    from _internal.win32_2pc_engine.mutex import Win32NamedMutex
    from _internal.win32_2pc_engine.promoter import _assert_repo_not_readonly_online

    assert has_forbidden_inline_hmac({"hmac_sha256": "deadbeef"}) is True
    assert has_forbidden_inline_hmac({"schema_version": "gov-manifest-v2", "files": {}}) is False
    assert is_extra_governance_tcb_rel("../.github/workflows/ci.yml") is True
    assert is_extra_governance_tcb_rel("../tmp/evil.py") is False

    online_root = tmp_path / "NK Proget" / "Online" / "DemoApp"
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        _assert_repo_not_readonly_online(online_root, online_root, online_root / ".staging")
    _assert_repo_not_readonly_online(tmp_path / "ok_repo", tmp_path / "ok_repo", tmp_path / "ok_repo" / ".staging")

    with acquire_sorted_oracle_mutexes(tmp_path, ["oracle_lock.json", "governance_lock.json"]):
        m_name = f"Local\\NK_TestMutex_{tmp_path.name[:16]}"
        with Win32NamedMutex(m_name, timeout_ms=2000, is_path=False) as mtx:
            assert mtx.acquired is True
        assert mtx.acquired is False
