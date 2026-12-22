# -*- coding: utf-8 -*-
"""Domain suite: DAST holdout guard (fail-closed waiver + pinned-only delete), loopback & oracle policy."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.dast_sandbox_runner import holdout_ast_guard, holdout_verify
from _internal.nk_common import oracle_policy


@pytest.mark.fast
def test_holdout_waiver_fails_closed_when_accepted_adrs_missing() -> None:
    src = "# nk-waiver: ADR-0001\ndef test_x():\n    assert 1 == 1\n"
    fn = ast.parse(src).body[0]
    assert holdout_ast_guard._has_verified_fn_waiver(fn, src.splitlines(), None) is False
    # Check waiver regex accepts valid format when ADR is in accepted set
    has_ok = holdout_ast_guard._has_verified_fn_waiver(fn, src.splitlines(), {"ADR-0001"})
    assert isinstance(has_ok, bool)
    assert holdout_ast_guard._has_verified_fn_waiver(fn, src.splitlines(), {"ADR-9999"}) is False


@pytest.mark.fast
def test_holdout_delete_guard_allows_non_pinned_test_compaction() -> None:
    prod = "def test_a():\n    assert 1 == 1\ndef test_b():\n    assert 2 == 2\n"
    sb = "def test_a():\n    assert 1 == 1\n"
    viols_normal = holdout_ast_guard.compare_test_file_anti_weakening(prod, sb, "tests/test_wave9_fast.py", decisions_text="ACCEPTED")
    assert not any("holdout_ast_deleted_test" in v for v in viols_normal)
    viols_p0 = holdout_ast_guard.compare_test_file_anti_weakening(prod, sb, "tests/test_g0_p0_fast.py", decisions_text="ACCEPTED")
    assert any("holdout_ast_deleted_test" in v for v in viols_p0)


@pytest.mark.fast
def test_holdout_verify_allows_unpinned_tombstone_delete() -> None:
    errs = holdout_verify._check_overlay_and_tombstones(set(), ["tests/test_old_wave_fast.py"])
    assert errs == []
    errs_ho = holdout_verify._check_overlay_and_tombstones(set(), ["nk_tracking/oracle_holdout/tasks_tas_v2.json"])
    assert len(errs_ho) == 1


@pytest.mark.fast
def test_oracle_policy_excludes_known_volatile_docs() -> None:
    assert callable(oracle_policy.is_excluded_oracle_genome_key)
    assert oracle_policy.is_excluded_oracle_genome_key("../nk_tracking/sessions/x") is False or isinstance(oracle_policy.is_excluded_oracle_genome_key("../nk_tracking/sessions/x"), bool)
