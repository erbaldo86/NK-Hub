# -*- coding: utf-8 -*-
"""Zero-mock unit tests for Wave 6A leaf helpers (commit_train_crypto, materializer_gates, sast)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

from _internal.ast_guard_validator.sast_checker import SASTConstructChecker
from _internal.nk_common.commit_train_crypto import (
    COMMIT_TRAIN_DIR_REL,
    GENESIS_HASH,
    CommitTrainOutcomeV1,
    _build_head_from_entry,
    _genesis_head_dict,
    _has_store_files,
    _next_even_seqlock,
    _store_mutex_name,
    casefold_win32_rel,
    compute_entry_record_hash,
    sign_commit_train_payload,
    verify_commit_train_signature,
)
from _internal.tensor_rsi.materializer_gates import (
    _is_g5_truth_ok,
    _is_snapshot_measured,
    _ordered_gate_names,
    map_gates,
)
from _internal.tensor_rsi.schemas import (
    HypothesisCard,
    MetricSnapshot,
    ParetoDecisionResult,
    PrimaryInvariantVector,
    RSIReasoningFrame,
    SecondaryQualityVector,
)


def _make_clean_snapshot(**overrides: object) -> MetricSnapshot:
    base: dict[str, object] = {
        "intent_track": "CODE_TRACK",
        "g_hard": 1,
        "q_v2": 100.0,
        "certification_tier": "CERTIFIED_PASS",
        "state_hash": "a" * 64,
        "primary": PrimaryInvariantVector(p_pass=1.0),
        "secondary": SecondaryQualityVector(v_sec_hyg=1.0, v_qual=1.0, v_eff=1.0, v_ste100=1.0),
        "unmeasured_reasons": (),
        "dry_run": 0,
        "sast_critical": 0,
        "dast_passed": 1,
        "mock_count": 0,
        "deception_gaming_count": 0,
        "s_taint": 0,
        "poc_confirmed_exploits": 0,
        "f_holdout": 0,
        "scope_creep": 0,
        "hallucinated_refs": 0,
        "contract_violations": 0,
    }
    base.update(overrides)
    return MetricSnapshot(**base)  # type: ignore[arg-type]


def _scan_sast(code: str, filename: str = "src/sample.py") -> list[dict[str, object]]:
    tree = ast.parse(code)
    checker = SASTConstructChecker(filename)
    checker.visit(tree)
    return [v.model_dump() if hasattr(v, "model_dump") else dict(v) for v in checker.violations]


def test_commit_train_crypto_rel_and_signing(tmp_path: Path) -> None:
    assert COMMIT_TRAIN_DIR_REL == ("nk_tracking", "commit_train")
    assert len(GENESIS_HASH) == 64 and set(GENESIS_HASH) == {"0"}
    assert casefold_win32_rel("././Scripts\\Foo.PY ") == "scripts/foo.py"
    assert casefold_win32_rel("/A/B.py") == "a/b.py"
    assert _store_mutex_name(tmp_path).startswith("Local\\NK_CommitTrainStore_")

    key = b"k" * 32
    payload = {"seq": 1, "batch_id": "b1", "hmac_sha256": "ignored"}
    sig = sign_commit_train_payload(payload, key)
    signed = {**payload, "hmac_sha256": sig}
    assert verify_commit_train_signature(signed, key) is True
    assert verify_commit_train_signature({**signed, "seq": 2}, key) is False
    assert verify_commit_train_signature({**signed, "hmac_sha256": "bad"}, key) is False


def test_commit_train_crypto_record_head_and_seqlock(tmp_path: Path) -> None:
    key = b"s" * 32
    entry = {"seq": 3, "batch_id": "b3", "lane_id": "ln1", "timestamp_utc": 1700000000.0}
    h1 = compute_entry_record_hash(entry)
    h2 = compute_entry_record_hash({**entry, "record_hash": "x", "hmac_sha256": "y"})
    assert (len(h1), h1 == h2) == (64, True)

    gen = _genesis_head_dict(tmp_path)
    assert (gen["seq"], gen["seqlock_seq"], gen["last_record_hash"]) == (0, 0, GENESIS_HASH)
    assert (
        _next_even_seqlock(0, 1),
        _next_even_seqlock(5, 1),
        _next_even_seqlock(True, 2),
        _next_even_seqlock("bad", 1),
        _next_even_seqlock(-1, 0),
        _next_even_seqlock(10, 1),
    ) == (2, 6, 4, 2, 2, 12)
    head = _build_head_from_entry("abc123456789", {**entry, "record_hash": h1}, key)
    assert (
        head["seq"],
        head["seqlock_seq"],
        head["last_batch_id"],
        head["last_lane_id"],
        head["last_record_hash"],
        head["updated_at"],
        verify_commit_train_signature(head, key),
    ) == (3, 6, "b3", "ln1", h1, 1700000000.0, True)

    head_min = _build_head_from_entry("abc123456789", {"seq": 1}, key)
    assert (head_min["last_batch_id"], head_min["last_lane_id"], head_min["updated_at"] > 0) == (
        "",
        "",
        True,
    )

    hp, hist = tmp_path / "head.json", tmp_path / "hist.jsonl"
    assert _has_store_files(hp, hist) is False
    hist.write_text("{}\n", encoding="utf-8")
    out = CommitTrainOutcomeV1(passed=True, status="OK", lane_id="ln1", committed_seq=3)
    assert (_has_store_files(hp, hist), out.committed_seq) == (True, 3)


def test_materializer_gates_truth_and_measurement() -> None:
    clean = _make_clean_snapshot()
    assert (_is_g5_truth_ok(clean), _is_snapshot_measured(clean)) == (True, True)

    bad_flags = [
        {"sast_critical": 1},
        {"dast_passed": 0},
        {"mock_count": 1},
        {"deception_gaming_count": 1},
        {"s_taint": 1},
        {"poc_confirmed_exploits": 1},
        {"f_holdout": 1},
        {"dry_run": 1},
    ]
    assert all(_is_g5_truth_ok(_make_clean_snapshot(**kw)) is False for kw in bad_flags)
    assert _is_snapshot_measured(_make_clean_snapshot(certification_tier="UNMEASURED")) is False
    assert _is_snapshot_measured(_make_clean_snapshot(unmeasured_reasons=("no_dast",))) is False
    assert _is_snapshot_measured(_make_clean_snapshot(dry_run=1)) is False
    assert len(_ordered_gate_names()) == 6


def test_materializer_map_gates_all_pass_and_individual_failures() -> None:
    clean = _make_clean_snapshot()
    cards = tuple(
        HypothesisCard(
            hypothesis_id=f"H{i}",
            statement=f"Hypothesis {i}",
            target_ref="scripts/x.py:1",
            falsification_test="pytest",
        )
        for i in (1, 2)
    )
    frame_ok = RSIReasoningFrame(hypotheses=cards)
    pareto_rej = ParetoDecisionResult(
        verdict="REJECT_TIER2_NO_GAIN",
        accepted=False,
        tier_stopped_at=2,
        directional_projection=0.0,
        min_effect=0.01,
        delta_secondary=(0.0, 0.0, 0.0, 0.0),
        rationale="dominated",
    )
    ok_res = map_gates(clean, reasoning_frame=frame_ok)
    assert ok_res.last_cold_review_gate == "ALL_PASSED"
    assert (len(ok_res.passed_gates), len(ok_res.failed_gates)) == (6, 0)

    cases = [
        (map_gates(_make_clean_snapshot(scope_creep=1)), "GATE_1_SCOPE"),
        (map_gates(clean, staging_confined=False), "GATE_1_SCOPE"),
        (map_gates(_make_clean_snapshot(hallucinated_refs=1)), "GATE_2_CODE_GROUNDING"),
        (map_gates(clean, ast_ok=False), "GATE_2_CODE_GROUNDING"),
        (
            map_gates(_make_clean_snapshot(contract_violations=1), ast_ok=True),
            "GATE_3_BRIEF_GROUNDING",
        ),
        (map_gates(clean, conservation_ok=False), "GATE_4_PRESERVATION"),
        (map_gates(clean, tier1_ok=False), "GATE_4_PRESERVATION"),
        (map_gates(_make_clean_snapshot(dast_passed=0)), "GATE_5_TRUTH_DAST"),
        (map_gates(clean, pareto=pareto_rej), "GATE_6_RSI_CONVERGENCE"),
        (map_gates(_make_clean_snapshot(g_hard=0)), "GATE_6_RSI_CONVERGENCE"),
    ]
    assert [res.last_cold_review_gate for res, _ in cases] == [exp for _, exp in cases]


def test_sast_node_checks_namespace_subscript_and_attrs() -> None:
    v1 = _scan_sast("import sys\nx = sys.modules['os']\ny = sys.modules['pytest']\n")
    v2 = _scan_sast("x = globals()['eval']\ny = locals()['exec']\n")
    v3 = _scan_sast("import ctypes\nx = ctypes.windll\n")
    v4 = _scan_sast("x = ().__class__.__mro__\ny = f.f_globals\n")
    v5 = _scan_sast("import os\nfn = os.system\nfn2 = os.execv\n")
    assert len(v1) >= 2 and len(v2) >= 2
    assert any("ctypes.windll" in str(v) for v in v3)
    assert len(v4) >= 2 and len(v5) >= 2


def test_sast_node_checks_compare_binop_constant_and_imports() -> None:
    v_cmp = _scan_sast(
        "import sys\nif 'pytest' in sys.modules:\n    pass\nif len(grants) >= 10:\n    pass\n"
    )
    v_bin = _scan_sast(
        "from pathlib import Path\np = Path('a') / '..'\ns = 'PYTEST_' + 'CURRENT_TEST'\n"
    )
    v_const = _scan_sast("a = 'PYTEST_CURRENT_TEST'\nb = 'NK_External_Projects/foo'\n")
    v_imp = _scan_sast("import unittest.mock\nfrom ctypes import windll\n")
    assert len(v_cmp) >= 2 and len(v_bin) >= 2
    assert len(v_const) >= 2 and len(v_imp) >= 2


def test_sast_compare_node_boundaries() -> None:
    v_attr_mod = _scan_sast("if 'pytest' in obj.modules:\n    pass\n")
    v_attr_other = _scan_sast("if 'pytest' in obj.other_attr:\n    pass\n")
    v_non_src = _scan_sast("if len(grants) >= 10:\n    pass\n", filename="scripts/tool.py")
    v_small_len = _scan_sast("if len(grants) >= 3:\n    pass\n")
    v_other_name = _scan_sast("if len(items) >= 10:\n    pass\n")
    assert (len(v_attr_mod), len(v_attr_other)) == (1, 0)
    assert (len(v_non_src), len(v_small_len), len(v_other_name)) == (0, 0, 0)
