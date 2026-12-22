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

from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256, verify_oracle_lock_manifest
from _internal.win32_2pc_engine.hooks_canary_validator import _assert_hooks_json_preserves_pretooluse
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
    p0.write_text("def test_ok():\n    assert False\n", encoding="utf-8")
    res_bad = verify_oracle_lock_manifest(lf, tdir)
    assert res_bad["passed"] is False and any("modified:test_g0_p0_fast.py" in m for m in res_bad["mismatches"])


@pytest.mark.fast
def test_live_oracle_and_holdout_locks_verified() -> None:
    assert verify_oracle_lock_manifest(HUB_ROOT / "nk_tracking/oracle_lock.json", HUB_ROOT / "tests")["passed"] is True
    assert verify_oracle_lock_manifest(HUB_ROOT / "nk_tracking/oracle_lock_holdout.json", HUB_ROOT / "nk_tracking/oracle_holdout")["passed"] is True
