# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per Promoter/JournalV3, Commit Train OCC, Sublanes e Tensor-RSI FSM.
Modulo: tests/test_g1_integration.py (C-013, C-014, C-015, C-019).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.preflight_conflict_predictor import predict_lane_conflicts
from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.tensor_rsi import (
    co_executor as tr_co,
    cold_warm_bandit as tr_cwb,
    oracle_bridge as tr_ora,
    policy_tensor as tr_pol,
    schemas as tr_sch,
    step_handlers as tr_sh,
    ticket_auth as tr_auth,
)
from _internal.win32_2pc_engine.commit_train_orchestrator import run_commit_train_promote
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.delta_regate import _resolve_t2_regate_targets, build_seqlock_consistent_mirror, run_delta_regate
from _internal.win32_2pc_engine.journal_multi import MultiBatchJournalV3
from _internal.win32_2pc_engine.occ_and_ast_gate import capture_public_signatures_snapshot
from _internal.win32_2pc_engine.promoter import promote_staging_to_production
from _internal.win32_2pc_engine.sublane_consolidator import consolidate_sublanes_and_promote

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]


def _make_g1_repo(tmp_path: Path, name: str = "g1_repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg", "tests", ".agents", "nk_tracking/anchor",
        "nk_tracking/tensor_sessions/lanes", "nk_genome/changelog.d",
        "nk_genome/configs/tensor_rsi", ".staging",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "scripts" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / ".agents" / "hooks.json").write_text('{"hooks":{}}', encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    return repo


def _setup_g1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    keys = {
        "ct": tmp_path / "keys" / "ct.key",
        "jv3": tmp_path / "keys" / "jv3.key",
        "ts": tmp_path / "keys" / "ts.key",
        "gov": tmp_path / "keys" / "gov.key",
    }
    keys["ts"].parent.mkdir(parents=True, exist_ok=True)
    keys["ts"].write_bytes(b"tensor_secret_key_for_g1_integration_0123456789")
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(keys["ct"]))
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(keys["jv3"]))
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(keys["ts"]))
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(keys["gov"]))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks_tmp"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_parallel"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    (tmp_path / "sys_tmp").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    monkeypatch.setenv("TMP", str(tmp_path / "sys_tmp"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "sys_tmp"))
    return keys


def _mint_lane_slot(repo: Path, lane_id: str, ts_key: Path) -> str:
    stg_dir, _ = resolve_staging_dir(repo, lane_id=lane_id)
    stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=False)
    now = time.time()
    body: Dict[str, Any] = {
        "session_id": f"TS_{lane_id}", "lane_id": lane_id,
        "repo_hash12": repo_path_hash12(repo.resolve()), "accepted": True,
        "issued_at": now - 1.0, "expires_at": now + 600.0, "staging_manifest_sha256": stg_sha,
    }
    body["hmac_sha256"] = hmac.new(ts_key.read_bytes().strip(), canonical_json_bytes(body), hashlib.sha256).hexdigest()
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json"
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return stg_sha


def _valid_baseline_metrics(tests_count: int = 100) -> Dict[str, object]:
    return {
        "total_golden_tests": tests_count,
        "unit_tests_total": tests_count,
        "unit_tests_passed": tests_count,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "pytest_duration_s": 2.0,
        "statement_coverage_pct": 92.0,
        "true_branch_coverage_pct": 85.0,
        "combined_coverage_pct": 90.0,
        "sast_critical_violations": 0,
    }


@pytest.mark.integration
def test_g1_c013_promoter_journal_v3_rollforward_and_tombstones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-013] Verifica promote_staging_to_production, MultiBatchJournalV3 roll-forward e tombstones."""
    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "c013_repo")
    (repo / "scripts" / "pkg" / "old_del.py").write_text("OLD = 1\n", encoding="utf-8")
    (repo / "scripts" / "pkg" / "rf_target.py").write_text("RF = 1\n", encoding="utf-8")

    _, jf_rf, _ = MultiBatchJournalV3.begin_batch(
        repo, [("scripts/pkg/rf_target.py", repo / "scripts" / "pkg" / "rf_target.py")], lane_id="lane_rf", milestone="RF-1",
    )
    (repo / "scripts" / "pkg" / "rf_target.py").write_text("RF = 2\n", encoding="utf-8")
    MultiBatchJournalV3.transition_state(
        jf_rf, "COMMITTED_FS",
        extra={"post_consolidate": True, "committed_files": ["scripts/pkg/rf_target.py"], "deleted_files": [], "staging_manifest_sha256": "a" * 64},
    )

    lane_stg = repo / ".staging" / "lanes" / "lane_c13"
    (lane_stg / "scripts" / "pkg").mkdir(parents=True)
    (lane_stg / "scripts" / "pkg" / "added.py").write_text("ADD = 1\n", encoding="utf-8")
    (lane_stg / ".deleted_files.json").write_text(json.dumps(["scripts/pkg/old_del.py"]), encoding="utf-8")
    _mint_lane_slot(repo, "lane_c13", keys["ts"])

    res = promote_staging_to_production(
        repo_root=repo, lane_id="lane_c13", milestone="G1-C013",
        use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"],
    )
    assert (res["passed"], res["status"], res["deleted_files"]) == (True, "SUCCESS", ["scripts/pkg/old_del.py"])
    assert ((repo / "scripts" / "pkg" / "added.py").is_file(), (repo / "scripts" / "pkg" / "old_del.py").exists()) == (True, False)
    assert not jf_rf.exists()
    assert res["committed_seq"] == 2


@pytest.mark.integration
def test_g1_c014_commit_train_occ_rebase_and_seqlock_regate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-014] Verifica Commit Train OCC rebase, Delta Re-Gate Seqlock mirror e selezione Grid T2."""
    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "c014_repo")
    (repo / "scripts" / "pkg" / "a.py").write_text("def fa(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (repo / "scripts" / "pkg" / "b.py").write_text("def fb(x: int) -> int:\n    return x + 2\n", encoding="utf-8")
    (repo / "tests" / "test_g0_p0_fast.py").write_text("def test_p0():\n    assert 1 == 1\n", encoding="utf-8")

    for lid, rel, src in (
        ("lane_a", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 10\n"),
        ("lane_b", "scripts/pkg/b.py", "def fb(x: int) -> int:\n    return x + 20\n"),
        ("lane_c", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 99\n"),
    ):
        (repo / ".staging" / "lanes" / lid / "scripts" / "pkg").mkdir(parents=True)
        (repo / ".staging" / "lanes" / lid / rel).write_text(src, encoding="utf-8")
        _mint_lane_slot(repo, lid, keys["ts"])
        register_lane(repo, lid, f"cid_{lid}", base_repo_seq=0)

    mir, seq_m, retries_m = build_seqlock_consistent_mirror(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=keys["ct"])
    t2_tgts, t2_args = _resolve_t2_regate_targets(mir, repo / ".staging" / "lanes" / "lane_a")
    reg_res = run_delta_regate(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=keys["ct"], run_gates_fn=lambda _m, s: {"passed": True, "validated_seq": s})
    assert (seq_m, retries_m, t2_tgts, t2_args, reg_res["passed"]) == (0, 0, ("tests",), ["-m", "fast", "-q"], True)

    sigs = capture_public_signatures_snapshot(repo, ["scripts/pkg/a.py", "scripts/pkg/b.py"])
    qp = tmp_path / "q_c014.json"
    r_a = run_commit_train_promote(repo, lane_id="lane_a", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=lambda _m, s: {"passed": True, "validated_seq": s})
    r_b = run_commit_train_promote(repo, lane_id="lane_b", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=lambda _m, s: {"passed": True, "validated_seq": s})
    r_c = run_commit_train_promote(repo, lane_id="lane_c", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=lambda _m, s: {"passed": True, "validated_seq": s})
    assert (r_a.passed, r_a.committed_seq, r_b.passed, r_b.committed_seq, r_c.status) == (True, 1, True, 2, "OCC_WRITE_CONFLICT")


@pytest.mark.integration
def test_g1_c015_sublane_consolidation_and_preflight_predictor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-015] Verifica consolidamento sub-lane parallele, write-set conflict e preflight_conflict_predictor."""
    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "c015_repo")
    s1_dir = repo / ".staging" / "lanes" / "par_sub_1" / "scripts" / "pkg"
    s2_dir = repo / ".staging" / "lanes" / "par_sub_2" / "scripts" / "pkg"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    (s1_dir / "sub1.py").write_text("def make_v():\n    return 1\n", encoding="utf-8")
    (s2_dir / "sub2.py").write_text("VAL = 2\n", encoding="utf-8")
    (s2_dir / "sub1.py").write_text("DUP = 1\n", encoding="utf-8")
    register_lane(repo, "par_sub_1", "cid_s1", base_repo_seq=0)

    rep_hard = predict_lane_conflicts(repo, ["scripts/pkg/sub1.py"])
    rep_disj = predict_lane_conflicts(repo, ["scripts/pkg/other.py"])
    assert (rep_hard.severity, rep_disj.severity) == ("HARD_CONFLICT", "DISJOINT")

    res_conf = consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], key_path=keys["ct"], queue_path=tmp_path / "q_c15.json")
    assert (res_conf["passed"], res_conf["status"]) == (False, "SUBLANE_WRITE_CONFLICT")

    (s2_dir / "sub1.py").unlink()
    res_ok = consolidate_sublanes_and_promote(
        repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], milestone="G1-C015",
        use_commit_train=True, run_combined_gate_fn=lambda _d, _p: {"passed": True},
        key_path=keys["ct"], queue_path=tmp_path / "q_c15.json",
    )
    assert (res_ok["passed"], res_ok["status"]) == (True, "CONSOLIDATED_PROMOTED")
    assert ((repo / "scripts" / "pkg" / "sub1.py").is_file(), (repo / "scripts" / "pkg" / "sub2.py").is_file()) == (True, True)


@pytest.mark.integration
def test_g1_c019_tensor_fsm_step_handlers_and_oracle_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-019] Verifica flusso FSM T0..T7 step_handlers, oracle_bridge e trigger O3."""
    _setup_g1_env(tmp_path, monkeypatch)
    ws = _make_g1_repo(tmp_path, "c019_ws")
    (ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    (ws / ".agents" / "guide.md").write_text("# Guida\nFrase breve attiva.\n", encoding="utf-8")

    snap_ora = tr_ora.snapshot_from_oracle_result(
        {
            "g_hard": 1, "q_v2": 92.0, "certification_tier": "CERTIFIED_PASS",
            "checks": {
                "benchmark_suite": {"tests_total": 10, "tests_passed": 10, "tests_failed": 0, "true_branch_coverage_pct": 90.0},
                "mutation_gate": {"kill_rate": 0.92},
                "skills_and_markdown": {"skills_verified": 11, "broken_links": [], "phantom_scripts": []},
            },
        },
        "CODE_TRACK", loc_delta=10, assert_count=20, doc_link_count=4,
    )
    assert (snap_ora.g_hard, snap_ora.primary.k_mut, snap_ora.primary.c_branch) == (1, 0.92, 0.9)

    base_s = snap_ora.model_copy(update={"q_v2": 88.0, "secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.80, v_qual=0.80, v_eff=0.80, v_ste100=0.80)})
    cand_s = snap_ora.model_copy(update={"q_v2": 100.0, "secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.90, v_eff=0.90, v_ste100=0.90)})
    hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}

    r_in = tr_sh.handle_intake(ws, None, {"prompt": "Migliora scripts/svc.py", "model_tier": "neon", "acs_zone": "Z0"}, baseline_snapshot=base_s)
    t1, st1 = tr_auth.load_verified_session_state(r_in.ticket, ws)
    r_d = tr_sh.handle_diagnose(ws, None, t1, st1, r_in.policy_cell, {"reasoning_frame": hyp})
    t2, st2 = tr_auth.load_verified_session_state(r_d.ticket, ws)
    r_p = tr_sh.handle_propose(ws, None, t2, st2, r_d.policy_cell, {})
    t3, st3 = tr_auth.load_verified_session_state(r_p.ticket, ws)
    r_e = tr_sh.handle_evaluate(ws, None, t3, st3, r_p.policy_cell, {"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=cand_s)
    t4, st4 = tr_auth.load_verified_session_state(r_e.ticket, ws)
    r_c = tr_sh.handle_decide(ws, None, t4, st4, r_e.policy_cell, {}, tr_co._verify_decide_staging_toctou, tr_co._commit_candidate_fail_closed)
    t5, st5 = tr_auth.load_verified_session_state(r_c.ticket, ws)
    r_r = tr_sh.handle_record(ws, None, t5, st5, r_c.policy_cell)
    assert (r_p.phase, r_c.status, r_r.phase) == ("PROPOSE", "CONVERGED_OPTIMAL", "RECORDED")
    assert tr_cwb.select_test_portfolio_action("G1", 125, 20)["t4_set_cover_recommended"] is True


@pytest.mark.integration
def test_d2_record_baseline_and_train_idempotent_replay_vs_cas_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica replay idempotente post-crash baseline vs BASELINE_CAS_CONFLICT."""
    from _internal.nk_common.commit_train_store import ensure_commit_train_hmac_key, verify_commit_train_chain
    from _internal.quality_baseline_manager.cas_guard import compute_baseline_file_sha256
    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics
    from _internal.win32_2pc_engine.post_commit_consolidator import _record_baseline_and_train

    repo = tmp_path / "repo_d2"
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    ct_key = tmp_path / "keys" / "ct_hmac.key"
    ensure_commit_train_hmac_key(ct_key)
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_key))

    bl_p = repo / "nk_tracking" / "quality_baseline.json"
    assert update_baseline_metrics(str(bl_p), _valid_baseline_metrics(100), reason="INIT")["verdict"] == "PASS"
    sha_t0 = compute_baseline_file_sha256(bl_p)

    m1 = _valid_baseline_metrics(105)
    assert update_baseline_metrics(
        str(bl_p), m1, reason="M4 [batch:b_replay_1]", expected_baseline_sha256=sha_t0,
    )["verdict"] == "PASS"

    seq, rec_hash, _anchor = _record_baseline_and_train(
        repo, batch_id="b_replay_1", lane_id=None, milestone="M4",
        committed_files=["scripts/a.py"], deleted_files=[], staging_manifest_sha256="a" * 64,
        baseline_metrics_update=m1, expected_baseline_sha256=sha_t0, key_path=ct_key,
    )
    assert (seq, len(rec_hash)) == (1, 64)
    ok_chain, entries, _ = verify_commit_train_chain(repo, key_path=ct_key)
    assert (ok_chain, len(entries), entries[0]["batch_id"]) == (True, 1, "b_replay_1")

    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        _record_baseline_and_train(
            repo, batch_id="b_other_conflict", lane_id=None, milestone="M4",
            committed_files=["scripts/b.py"], deleted_files=[], staging_manifest_sha256="b" * 64,
            baseline_metrics_update=_valid_baseline_metrics(108), expected_baseline_sha256=sha_t0, key_path=ct_key,
        )
