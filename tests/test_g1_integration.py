# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per Promoter/JournalV3, Commit Train OCC, Sublanes e Tensor-RSI FSM.
Modulo: tests/test_g1_integration.py (C-013, C-014, C-015, C-019).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
from _internal.nk_common.preflight_conflict_predictor import predict_lane_conflicts
from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.tensor_rsi import (
    co_executor as tr_co,
    co_executor as tr_ce,
    cold_warm_bandit as tr_cwb,
    materializer as tr_mat,
    oracle_bridge as tr_ora,
    oracle_bridge as tr_ob,
    pareto_gate as tr_par,
    policy_tensor as tr_pol,
    schemas as tr_sch,
    step_handlers as tr_sh,
    ticket_auth as tr_auth,
)
from _internal.win32_2pc_engine import (
    commit_train_orchestrator as w2_cto,
    delta_regate as w2_dr,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
)
from _internal.win32_2pc_engine.commit_train_orchestrator import run_commit_train_promote
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.delta_regate import _resolve_t2_regate_targets, build_seqlock_consistent_mirror, run_delta_regate
from _internal.win32_2pc_engine.journal_multi import MultiBatchJournalV3
from _internal.win32_2pc_engine.lock_refreeze import verify_impacted_locks_pre_swap
from _internal.win32_2pc_engine.occ_and_ast_gate import capture_public_signatures_snapshot
from _internal.win32_2pc_engine.promoter import promote_staging_to_production
from _internal.win32_2pc_engine.sublane_consolidator import consolidate_sublanes_and_promote

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]


def _mk_snap(**overrides: Any) -> tr_sch.MetricSnapshot:
    prim_kw: Dict[str, Any] = {
        "p_pass": 1.0, "k_mut": 0.90, "c_branch": 0.88,
        "critical_count": 0, "high_count": 0, "doc_drift_count": 0, "semantic_drift_count": 0,
    }
    for key in list(prim_kw):
        if key in overrides:
            prim_kw[key] = overrides.pop(key)
    sec_kw: Dict[str, Any] = {"v_sec_hyg": 0.80, "v_qual": 0.80, "v_eff": 0.80, "v_ste100": 0.80}
    for key in list(sec_kw):
        if key in overrides:
            sec_kw[key] = overrides.pop(key)
    base_kw: Dict[str, Any] = {
        "intent_track": "CODE_TRACK", "g_hard": 1, "q_v2": 90.0, "delta_k": 1,
        "certification_tier": "CERTIFIED_PASS", "state_hash": "a" * 64,
        "primary": tr_sch.PrimaryInvariantVector(**prim_kw),
        "secondary": tr_sch.SecondaryQualityVector(**sec_kw),
        "tests_total": 12, "failed_tests": 0, "tests_skipped": 0,
        "assert_count": 24, "doc_link_count": 4, "skill_count": 11,
    }
    base_kw.update(overrides)
    return tr_sch.MetricSnapshot(**base_kw)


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


def _create_junction(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_junction(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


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


@pytest.mark.integration
def test_w0_preswap_refreeze_external_tests_and_atomic_changelog_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] [C-016] Verifica assenza deadlock COMMITTED_FS su tests/ esterni, pre-swap check e ordine CAS->changelog."""
    keys = _setup_g1_env(tmp_path, monkeypatch)

    ext_repo = tmp_path / "ext_app_repo"
    for rel in ("src_app", "tests", "scripts", "nk_tracking", ".staging/lanes/la/tests", ".staging/lanes/la/scripts"):
        (ext_repo / rel).mkdir(parents=True, exist_ok=True)
    (ext_repo / "scripts" / "app_mod.py").write_text("V = 1\n", encoding="utf-8")
    (ext_repo / "tests" / "test_app.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(
        ext_repo / "nk_tracking" / "governance_lock.json",
        ext_repo / "scripts",
        {"app_mod.py": compute_lf_sha256(ext_repo / "scripts" / "app_mod.py")},
    )
    (ext_repo / ".staging" / "lanes" / "la" / "scripts" / "app_mod.py").write_text("V = 2\n", encoding="utf-8")
    (ext_repo / ".staging" / "lanes" / "la" / "tests" / "test_app.py").write_text("def test_a():\n    assert 2 == 2\n", encoding="utf-8")
    _mint_lane_slot(ext_repo, "la", keys["ts"])

    res_ext = promote_staging_to_production(
        repo_root=ext_repo, lane_id="la", milestone="EXT-OK",
        use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"],
    )
    assert (res_ext["passed"], "governance_lock.json" in res_ext["refrozen_locks"]) == (True, True)
    assert (list(MultiBatchJournalV3.get_active_batches_dir(ext_repo).glob("*.json")) if MultiBatchJournalV3.get_active_batches_dir(ext_repo).exists() else []) == []

    hub_repo = _make_g1_repo(tmp_path, "hub_preswap")
    (hub_repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(
        hub_repo / "nk_tracking" / "oracle_lock.json",
        hub_repo / "tests",
        {"test_u.py": compute_lf_sha256(hub_repo / "tests" / "test_u.py")},
    )
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        verify_impacted_locks_pre_swap(hub_repo, ["tests/test_u.py"], has_valid_gov_token=False)

    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics
    from _internal.win32_2pc_engine.post_commit_consolidator import consolidate_post_commit

    ord_repo = _make_g1_repo(tmp_path, "ord_repo")
    bl_p = ord_repo / "nk_tracking" / "quality_baseline.json"
    update_baseline_metrics(str(bl_p), _valid_baseline_metrics(100), reason="INIT")
    frag = ord_repo / "nk_genome" / "changelog.d" / "frag1.md"
    frag.write_text("## `[9.9.9]` Ord\n- item\n", encoding="utf-8")
    pn_before = (ord_repo / "nk_genome" / "PATCH_NOTES.md").read_text(encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        consolidate_post_commit(
            ord_repo, batch_id="b_fail", lane_id=None, milestone="ORD",
            committed_files=["scripts/pkg/x.py"], deleted_files=[], staging_manifest_sha256="a" * 64,
            baseline_metrics_update=_valid_baseline_metrics(105), expected_baseline_sha256="0" * 64, key_path=keys["ct"],
        )
    assert (frag.is_file(), (ord_repo / "nk_genome" / "PATCH_NOTES.md").read_text(encoding="utf-8") == pn_before) == (True, True)


@pytest.mark.integration
def test_w0_seqlock_anti_torn_mirror_and_tia_deleted_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014] Verifica blocco Seqlock anti-torn-mirror e inclusione .deleted_files.json in TIA T2."""
    from _internal.nk_common.commit_train_store import set_commit_train_seqlock

    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "seqlock_repo")
    stg = repo / ".staging" / "lanes" / "l_sl"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")

    sl_head = set_commit_train_seqlock(repo, writing=True, key_path=keys["ct"])
    assert (sl_head["seqlock_writing"], sl_head["seqlock_seq"] % 2) == (True, 1)
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        build_seqlock_consistent_mirror(repo, stg, lane_id="l_sl", max_seqlock_retries=2, key_path=keys["ct"])

    sl_idle = set_commit_train_seqlock(repo, writing=False, key_path=keys["ct"])
    assert (sl_idle["seqlock_writing"], sl_idle["seqlock_seq"] % 2) == (False, 0)
    mir, _seq, _ret = build_seqlock_consistent_mirror(repo, stg, lane_id="l_sl", max_seqlock_retries=2, key_path=keys["ct"])
    assert (mir / "scripts" / "x.py").is_file()

    (mir / "tests").mkdir(parents=True, exist_ok=True)
    (mir / "tests" / "test_g0_p0_fast.py").write_text("def test_p0():\n    assert 1 == 1\n", encoding="utf-8")
    mf_src = Path(__file__).resolve().parent.parent / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
    (mir / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True, exist_ok=True)
    (mir / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").write_text(mf_src.read_text(encoding="utf-8"), encoding="utf-8")
    stg_del = tmp_path / "stg_del_only"
    stg_del.mkdir(parents=True)
    (stg_del / ".deleted_files.json").write_text('["scripts/win32_2pc_engine.py"]', encoding="utf-8")
    tgts, extra = _resolve_t2_regate_targets(mir, stg_del)
    assert ("tests/test_g1_integration.py" in tgts, extra) == (True, ["-q"])


@pytest.mark.integration
def test_w0_sublane_parent_rollback_and_reparse_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-015] Verifica rollback parent_stg su failure e blocco reparse sugli antenati in sublane_consolidator."""
    from _internal.nk_common.commit_train_store import append_commit_train_entry

    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "sub_rb_repo")
    append_commit_train_entry(
        repo, batch_id="b_prev", lane_id="other", milestone="M",
        committed_files=["scripts/pkg/sub_add.py"], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=keys["ct"],
    )
    parent_stg = repo / ".staging" / "lanes" / "par_rb"
    (parent_stg / "scripts" / "pkg").mkdir(parents=True)
    (parent_stg / "scripts" / "pkg" / "parent_keep.py").write_text("P = 1\n", encoding="utf-8")
    sub_stg = repo / ".staging" / "lanes" / "par_rb_s1"
    (sub_stg / "scripts" / "pkg").mkdir(parents=True)
    (sub_stg / "scripts" / "pkg" / "sub_add.py").write_text("S = 2\n", encoding="utf-8")

    res_fail = consolidate_sublanes_and_promote(
        repo, "par_rb", sublane_ids=["par_rb_s1"], base_seq=0, milestone="RB-FAIL",
        use_commit_train=True, run_combined_gate_fn=lambda _d, _p: {"passed": True},
        key_path=keys["ct"], queue_path=tmp_path / "q_rb.json",
    )
    assert (res_fail["passed"], res_fail["status"]) == (False, "OCC_WRITE_CONFLICT")
    assert ((parent_stg / "scripts" / "pkg" / "parent_keep.py").is_file(), (parent_stg / "scripts" / "pkg" / "sub_add.py").exists()) == (True, False)

    outside = tmp_path / "outside_sub"
    outside.mkdir(parents=True)
    (outside / "evil.py").write_text("EVIL = 1\n", encoding="utf-8")
    rep_repo = _make_g1_repo(tmp_path, "sub_rep_repo")
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts").mkdir(parents=True)
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts" / "good.py").write_text("G = 1\n", encoding="utf-8")
    par_rp = rep_repo / ".staging" / "lanes" / "rp"
    par_rp.mkdir(parents=True)
    junc_scripts = par_rp / "scripts"
    _create_junction(junc_scripts, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            consolidate_sublanes_and_promote(
                rep_repo, "rp", sublane_ids=["rp_s1"],
                use_commit_train=True, run_combined_gate_fn=lambda _d, _p: {"passed": True},
                key_path=keys["ct"], queue_path=tmp_path / "q_rp.json",
            )
        assert not (outside / "good.py").exists()
    finally:
        _remove_junction(junc_scripts)


@pytest.mark.integration
def test_gt14_promoter_clears_orphaned_seqlock_and_recovers_prepared_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica reset seqlock orfano dopo crash PREPARED ed eccezione post-swap."""
    from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock
    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics

    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "gt14_seqlock_repo")
    app_p = repo / "scripts" / "pkg" / "app.py"
    app_p.write_text("V = 1\n", encoding="utf-8")
    update_baseline_metrics(str(repo / "nk_tracking" / "quality_baseline.json"), _valid_baseline_metrics(100), reason="INIT")

    _, jf_prep, _ = MultiBatchJournalV3.begin_batch(repo, [("scripts/pkg/app.py", app_p)], lane_id="l_crash", milestone="CR")
    app_p.write_text("V = 999\n", encoding="utf-8")
    set_commit_train_seqlock(repo, writing=True, key_path=keys["ct"])

    (repo / ".staging" / "lanes" / "l_rec" / "scripts" / "pkg").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_rec" / "scripts" / "pkg" / "app.py").write_text("V = 2\n", encoding="utf-8")
    _mint_lane_slot(repo, "l_rec", keys["ts"])
    res_ok = promote_staging_to_production(
        repo_root=repo, lane_id="l_rec", milestone="REC-1",
        use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"],
    )
    head_ok = read_commit_train_head(repo, key_path=keys["ct"])
    assert (res_ok["passed"], jf_prep.exists(), app_p.read_text(encoding="utf-8"), head_ok["seqlock_writing"]) == (True, False, "V = 2\n", False)

    (repo / ".staging" / "lanes" / "l_err" / "scripts" / "pkg").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_err" / "scripts" / "pkg" / "app.py").write_text("V = 3\n", encoding="utf-8")
    _mint_lane_slot(repo, "l_err", keys["ts"])
    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        promote_staging_to_production(
            repo_root=repo, lane_id="l_err", milestone="ERR-1",
            use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"],
            baseline_metrics_update=_valid_baseline_metrics(105), expected_baseline_sha256="0" * 64,
        )
    head_err = read_commit_train_head(repo, key_path=keys["ct"])
    assert (head_err["seqlock_writing"], head_err["seqlock_seq"] % 2) == (False, 0)



@pytest.mark.integration
def test_c014_delta_regate_seqlock_and_collect_targets(tmp_path: Path) -> None:
    """[C-014] Copre _is_seqlock_pending, _heads_seqlock_consistent, _collect_audit_targets e _resolve_audit_old_code."""
    assert w2_dr._is_seqlock_pending({"seqlock_writing": True}) is True
    assert w2_dr._is_seqlock_pending({"seqlock_seq": 3}) is True
    h1 = {"seq": 2, "seqlock_seq": 4, "last_record_hash": "a", "hmac_sha256": "b"}
    assert w2_dr._heads_seqlock_consistent(h1, h1) is True
    assert w2_dr._heads_seqlock_consistent({"seqlock_seq": 1}, h1) is False

    mir, stg, prod = tmp_path / "mir", tmp_path / ".staging", tmp_path / "prod"
    (mir / "scripts").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (prod / "scripts").mkdir(parents=True)
    (mir / "scripts" / "a.py").write_text("X = 2\n", encoding="utf-8")
    (stg / "scripts" / "a.py").write_text("X = 2\n", encoding="utf-8")
    (prod / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    assert len(w2_dr._collect_audit_targets(mir, staging_dir=stg)) == 1
    assert len(w2_dr._collect_audit_targets(mir, staging_dir=None)) == 1
    assert "X = 1" in w2_dr._resolve_audit_old_code(prod, stg, Path("scripts/a.py"), "X = 2\n")
    assert w2_dr._resolve_audit_old_code(prod, stg, Path("scripts/new.py"), "N = 1\n") == "N = 1\n"


@pytest.mark.integration
def test_c014_delta_regate_metrics_and_baseline_eval(tmp_path: Path) -> None:
    """[C-014] Copre _extract_pytest_metrics, _has_complete_coverage, _eval_fast_mode_invariants e _eval_regate_baseline."""
    pm = w2_dr._extract_pytest_metrics({"metrics": {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, "duration_s": 0.4})
    assert pm["total"] == 5 and w2_dr._has_filter_flags(["-k", "fast"]) is True
    assert w2_dr._has_complete_coverage({"statement_coverage_pct": 90.0, "true_branch_coverage_pct": 85.0, "combined_coverage_pct": 88.0}) is True
    assert w2_dr._eval_fast_mode_invariants(pm, True, True, 0)[0] is True
    assert w2_dr._eval_fast_mode_invariants(pm, True, False, 0)[0] is False
    assert w2_dr._eval_regate_baseline(tmp_path / "missing_bl.json", pm, True, True, 0)[0] is True
    bad_bl = tmp_path / "bad_bl.json"
    bad_bl.write_text("{corrupt", encoding="utf-8")
    assert w2_dr._eval_regate_baseline(bad_bl, pm, True, True, 0)[0] is False


@pytest.mark.integration
def test_c014_delta_regate_run_custom_gates_and_seqlock_exhaustion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-014] Copre _collect_staged_changed_paths, _resolve_t2_regate_targets, run_delta_regate e retry exhaustion."""
    stg = tmp_path / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    changed = w2_dr._collect_staged_changed_paths(stg)
    assert "scripts/x.py" in changed and "scripts/old.py" in changed
    assert w2_dr._resolve_t2_regate_targets(tmp_path, stg) == (("tests",), ["-m", "fast", "-q"])

    out = w2_dr.run_delta_regate(tmp_path, stg, run_gates_fn=lambda _m, seq: {"passed": True, "validated_seq": seq})
    assert out["passed"] is True and out["status"] == "PASS"

    monkeypatch.setattr(w2_dr, "_try_build_locked_mirror", lambda *_a, **_k: None)
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        w2_dr.build_seqlock_consistent_mirror(tmp_path, stg, max_seqlock_retries=1)


@pytest.mark.integration
def test_c014_commit_train_orchestrator_base_seq_and_outcomes(tmp_path: Path) -> None:
    """[C-014] Copre _fail_outcome, _build_success_outcome, _resolve_effective_base_seq e INVALID_LANE."""
    fail_o = w2_cto._fail_outcome("REGATE_FAILED", "l1", "err", rebases=1, barrier=True)
    assert fail_o.passed is False and fail_o.priority_barrier_used is True
    ok_o = w2_cto._build_success_outcome("l1", {"batch_id": "b1", "committed_seq": 3, "committed_files": [{"relative_path": "a.py"}]}, 0, False)
    assert ok_o.passed is True and ok_o.committed_seq == 3
    with pytest.raises(ValueError, match="base_seq"):
        w2_cto._resolve_effective_base_seq(tmp_path, "l1", True, key_path=None)
    assert w2_cto._resolve_effective_base_seq(tmp_path, "l1", 7, key_path=None) == 7
    assert w2_cto._resolve_effective_base_seq(tmp_path, "l1", -1, key_path=None) == 0
    inv = w2_cto.run_commit_train_promote(tmp_path, lane_id="")
    assert inv.status == "INVALID_LANE"


@pytest.mark.integration
def test_c015_sublane_consolidator_discover_and_collect(tmp_path: Path) -> None:
    """[C-015] Copre is_sublane_of, discover_sublanes, _resolve_explicit_sublanes e _collect_sublane_changes."""
    assert w2_sub.is_sublane_of("f2_a", "f2") is True
    assert w2_sub.is_sublane_of("f2", "f2") is False
    lanes_d = tmp_path / ".staging" / "lanes"
    (lanes_d / "f2_sub1" / "scripts").mkdir(parents=True)
    (lanes_d / "bad!name").mkdir(parents=True)
    (lanes_d / "f2_sub1" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (lanes_d / "f2_sub1" / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    found = w2_sub.discover_sublanes(tmp_path, "f2")
    assert len(found) == 1 and found[0][0] == "f2_sub1"
    with pytest.raises(ValueError, match="non e sub-lane"):
        w2_sub._resolve_explicit_sublanes(tmp_path, "f2", ["other_lane"])
    writes, deletes = w2_sub._collect_sublane_changes(tmp_path, "f2_sub1", lanes_d / "f2_sub1")
    assert "scripts/a.py" in writes and deletes == ["scripts/old.py"]


@pytest.mark.integration
def test_c015_sublane_consolidator_disjoint_and_conflicts(tmp_path: Path) -> None:
    """[C-015] Copre _detect_and_collect_disjoint_merge, _materialize_tmp_with_hashes e _run_structural_merge_check."""
    s1, s2 = tmp_path / "s1", tmp_path / "s2"
    s1.mkdir()
    s2.mkdir()
    (s1 / "a.json").write_text('{"x": 1}', encoding="utf-8")
    (s2 / "b.json").write_text('{"y": 2}', encoding="utf-8")
    (s2 / ".deleted_files.json").write_text('["c.txt"]', encoding="utf-8")
    mf, md, conf = w2_sub._detect_and_collect_disjoint_merge(tmp_path, [("s1", s1), ("s2", s2)])
    assert len(mf) == 2 and md == ["c.txt"] and conf == []

    tmp_m = tmp_path / "tmp_m"
    hashes = w2_sub._materialize_tmp_with_hashes(tmp_path, tmp_m, mf, md)
    assert "a.json" in hashes and w2_sub._run_structural_merge_check(tmp_m, "f2")["passed"] is True

    (s2 / "a.json").write_text("{}", encoding="utf-8")
    (s1 / ".deleted_files.json").write_text('["b.json"]', encoding="utf-8")
    _, _, conf2 = w2_sub._detect_and_collect_disjoint_merge(tmp_path, [("s1", s1), ("s2", s2)])
    assert len(conf2) == 2


@pytest.mark.integration
def test_c015_sublane_consolidator_snapshot_restore_and_verify(tmp_path: Path) -> None:
    """[C-015] Copre _snapshot_parent_staging, _restore_parent_staging_snapshot, _materialize_parent_verified e _resolve_merge_base_seq."""
    root = tmp_path / "ws_snap"
    p_stg, snap, tmp_m = root / ".staging" / "lanes" / "f2", tmp_path / "snap", tmp_path / "tmp_m"
    (p_stg / "scripts").mkdir(parents=True)
    (tmp_m / "scripts").mkdir(parents=True)
    pf = p_stg / "scripts" / "keep.py"
    pf.write_bytes(b"KEEP = 1\n")
    assert w2_sub._snapshot_parent_staging(p_stg, snap) is True
    pf.unlink()
    w2_sub._restore_parent_staging_snapshot(p_stg, snap, True)
    assert pf.read_bytes() == b"KEEP = 1\n"

    sub_f = tmp_path / "sub_new.py"
    sub_f.write_bytes(b"NEW = 2\n")
    (tmp_m / "scripts" / "new.py").write_bytes(b"NEW = 2\n")
    mf = {"scripts/keep.py": ("f2", pf), "scripts/new.py": ("f2_a", sub_f)}
    hashes = {"scripts/keep.py": hashlib.sha256(b"KEEP = 1\n").hexdigest(), "scripts/new.py": hashlib.sha256(b"NEW = 2\n").hexdigest()}
    w2_sub._materialize_parent_verified(root, p_stg, "f2", tmp_m, mf, ["old.py"], hashes)
    assert (p_stg / "scripts" / "new.py").is_file() and (p_stg / ".deleted_files.json").is_file()
    assert w2_sub._resolve_merge_base_seq(root, "f2", ["f2_a"], 4) == 4


@pytest.mark.integration
def test_c015_sublane_consolidator_promote_status_and_cleanup(tmp_path: Path) -> None:
    """[C-015] Copre consolidate_sublanes_and_promote su NO_SUBLANES_FOUND, SUBLANE_WRITE_CONFLICT e COMBINED_GATE_FAILED."""
    root = tmp_path / "ws_con"
    (root / ".staging" / "lanes").mkdir(parents=True)
    assert w2_sub.consolidate_sublanes_and_promote(root, "f2")["status"] == "NO_SUBLANES_FOUND"
    for sn in ("f2_a", "f2_b"):
        (root / ".staging" / "lanes" / sn).mkdir(parents=True)
        (root / ".staging" / "lanes" / sn / "dup.py").write_text("X = 1\n", encoding="utf-8")
    assert w2_sub.consolidate_sublanes_and_promote(root, "f2")["status"] == "SUBLANE_WRITE_CONFLICT"

    (root / ".staging" / "lanes" / "f2_b" / "dup.py").unlink()
    (root / ".staging" / "lanes" / "f2_b" / "uniq.py").write_text("Y = 2\n", encoding="utf-8")
    gate_fail = w2_sub.consolidate_sublanes_and_promote(root, "f2", run_combined_gate_fn=lambda _d, _l: {"passed": False})
    assert gate_fail["status"] == "COMBINED_GATE_FAILED"
    w2_sub._cleanup_after_promote(root, "f2", [("f2_a", root / ".staging" / "lanes" / "f2_a")], True, True)
    assert not (root / ".staging" / "lanes" / "f2_a").exists()


@pytest.mark.integration
def test_c016_tensor_session_guard_finalize_and_git_lock(tmp_path: Path) -> None:
    """[C-016] Copre _finalize_promotion_records e _wait_git_index_unlocked in tensor_session_guard."""
    root = tmp_path / "ws_fin"
    (root / "nk_tracking").mkdir(parents=True)
    (root / ".git").mkdir()
    assert w2_tsg._wait_git_index_unlocked(root, max_wait_s=0.0) is True
    (root / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    assert w2_tsg._wait_git_index_unlocked(root, max_wait_s=0.0) is False
    res = w2_tsg._finalize_promotion_records(root, "MS-FIN", [{"relative_path": "a.py"}], [], ["a.py"], "reason", False)
    assert res is False and (root / "nk_tracking" / "anchor" / "session_anchor.jsonl").is_file()


@pytest.mark.integration
def test_c016_delta_regate_audit_scripts_tree_paths(tmp_path: Path) -> None:
    """[C-016] Copre _audit_scripts_tree su file Python validi, vuoti e con errore sintassi."""
    mir, stg = tmp_path / "mir", tmp_path / ".staging"
    (mir / "scripts").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    assert w2_dr._audit_scripts_tree(mir, staging_dir=stg)["passed"] is True
    (mir / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (stg / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    assert w2_dr._audit_scripts_tree(mir, prod_root=tmp_path, staging_dir=stg)["passed"] is True
    (mir / "scripts" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    (stg / "scripts" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    rep = w2_dr._audit_scripts_tree(mir, prod_root=tmp_path, staging_dir=stg)
    assert rep["passed"] is False and len(rep["violations"]) >= 1



@pytest.mark.integration
def test_c017_step_handlers_confine_track_and_intake_halt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-017] Copre _confine_target_files, _resolve_intake_track e handle_intake HALT su AUDIT_RO/Z3."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "sh_c17.key"))
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    assert len(tr_sh._confine_target_files(tmp_path, ["scripts/ok.py"])) == 1
    with pytest.raises(tr_sh.TicketAuthError, match="fuori confine"):
        tr_sh._confine_target_files(tmp_path, [str(tmp_path / "scripts" / "ok.py")])
    with pytest.raises(tr_sh.TicketAuthError, match="traversal"):
        tr_sh._confine_target_files(tmp_path, ["../escape.py"])
    assert tr_sh._resolve_intake_track({"classified_track": "OPTIMIZATION"}) == "OPTIMIZATION"
    with pytest.raises(tr_sh.TicketAuthError, match="non valido"):
        tr_sh._resolve_intake_track({"classified_track": "BOGUS"})
    out = tr_sh.handle_intake(tmp_path, None, {"classified_track": "IMPROVEMENT", "tokens": 495_000, "target_files": ["scripts/ok.py"]})
    assert out.status == "HALT" and "HALT_CONTEXT_BUDGET" in out.summary


@pytest.mark.integration
def test_c017_step_handlers_propose_z3_halt_and_missing_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-017] Copre handle_propose HALT su Z3 e TicketAuthError su missing baseline in decide/record."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "sh_z3.key"))
    s1 = tr_sh.handle_intake(tmp_path, None, {"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=_mk_snap())
    tkt_obj, st = tr_auth.load_verified_session_state(s1.ticket, tmp_path)
    cell_z3 = tr_sh.build_policy_cell(tmp_path, "IMPROVEMENT", tokens_override=495_000)
    res_p = tr_sh.handle_propose(tmp_path, None, tkt_obj, st, cell_z3, {})
    assert res_p.status == "HALT" and "HALT_CONTEXT_BUDGET" in res_p.summary

    with pytest.raises(tr_sh.TicketAuthError, match="MISSING_BASELINE_SNAPSHOT"):
        tr_sh.handle_decide(tmp_path, None, tkt_obj, {**st, "baseline_snapshot": None}, s1.policy_cell, {}, lambda *_a: "", lambda *_a: "")
    with pytest.raises(tr_sh.TicketAuthError, match="MISSING_BASELINE_SNAPSHOT"):
        tr_sh.handle_record(tmp_path, None, tkt_obj, {**st, "baseline_snapshot": None}, s1.policy_cell)


@pytest.mark.integration
def test_c017_step_handlers_full_decide_and_record_cycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-017] Copre handle_diagnose, handle_propose, handle_evaluate, handle_decide e handle_record end-to-end."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "sh_full.key"))
    (tmp_path / ".staging" / "scripts").mkdir(parents=True)
    (tmp_path / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    ex = tr_ce.TensorRSICoExecutor(workspace_root=tmp_path)
    base = _mk_snap(q_v2=85.0, v_sec_hyg=0.70, tests_total=10, assert_count=10)
    s1 = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base)
    hyps = [
        {"hypothesis_id": "H1", "statement": "fix 1", "target_ref": "scripts/m.py:1", "falsification_test": "pytest -k 1"},
        {"hypothesis_id": "H2", "statement": "fix 2", "target_ref": "scripts/m.py:1", "falsification_test": "pytest -k 2"},
    ]
    s2 = ex.execute_step("diagnose", ticket=s1.ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]})
    s3 = ex.execute_step("propose", ticket=s2.ticket)
    cand = _mk_snap(q_v2=96.0, v_sec_hyg=0.90, tests_total=12, assert_count=12, c_branch=0.95, k_mut=0.95)
    s4 = ex.execute_step("evaluate", ticket=s3.ticket, input_data={"files_map": {"m.py": "X = 2\n"}}, candidate_snapshot=cand)
    s5 = ex.execute_step("decide", ticket=s4.ticket)
    s6 = ex.execute_step("record", ticket=s5.ticket)
    assert s5.pareto_decision is not None and s6.phase == "RECORDED"


@pytest.mark.integration
def test_c018_cold_warm_bandit_regimes_calibration_and_voi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre WARM_BANDIT, CALIBRATED_VOI, _compute_calibration_metrics, compute_voi_stop e wilson/jeffreys."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "cwb.key"))
    assert (tr_cwb.wilson_lcb_95(1.0, 0.0), tr_cwb.jeffreys_lcb_90_stochastic(0.0, 0.0)) == (0.0, 0.0)
    assert tr_cwb.compute_voi_stop(n_samples=5, g_hard=1, iteration=3, q_star=90.0, expected_improvement_k=1.0) == (None, False)
    voi_r, voi_stop = tr_cwb.compute_voi_stop(n_samples=35, g_hard=1, iteration=3, q_star=80.0, expected_improvement_k=1.0, max_iters=4)
    assert voi_r is not None
    assert voi_stop is True

    ops = ("SURGICAL_LOCAL_PATCH", "DECOMPOSITION_HELPER_EXTRACT")
    hist = [{"operator": ops[i % 2], "accepted": (i % 3 == 0), "predicted_accept_prob": 0.99} for i in range(32)]
    dec = tr_cwb.select_operator_cold_warm(hist, ops, prior_sig="sast_or_test_local", session_id="s1", step_seq=2, iteration=2, ledger_tail_hash="a" * 64, q_star=80.0, expected_improvement_k=1.0)
    assert dec.regime == "CALIBRATED_VOI"
    assert dec.calibration_degraded is True
    assert dec.thompson_seed_digest is not None


@pytest.mark.integration
def test_c018_cold_warm_bandit_pareto_archive_priors_and_conservation() -> None:
    """[C-018] Copre ParetoArchive (_evict_crowded), select_prior_signature, select_test_portfolio_action e conservation."""
    arch = tr_cwb.ParetoArchive(max_size=2)
    for i in range(3):
        arch.add_feasible({"file_count": 1, "delta_cc": 1, "score": float(i), "secondary": (0.8 + i * 0.05, 0.9 - i * 0.05)})
    assert len(arch.entries) <= 2
    assert tr_cwb.select_prior_signature(is_doc_track=True) == "doc_track"
    assert tr_cwb.select_prior_signature(acs_zone="Z2") == "high_context_or_multifile"
    assert tr_cwb.select_prior_signature(cc_or_loc_issue=True) == "complexity_or_loc"
    assert tr_cwb.select_prior_signature(c_branch=0.7) == "coverage_or_mutation"
    assert tr_cwb.select_test_portfolio_action("G1", 95, 40)["zone"] == "AMBER"
    assert tr_cwb.select_test_portfolio_action("G1", 125, 10)["zone"] == "RED"
    ok_c, _ = tr_cwb.check_conservation_invariants({"tests_total": 40, "contracts_covered": 10, "doc_link_count": 2, "skill_count": 11}, {"tests_total": 36, "contracts_covered": 10, "doc_link_count": 2, "skill_count": 11})
    assert ok_c is True


@pytest.mark.integration
def test_c018_materializer_nvme_eval_and_rel_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre _validate_rel_path, _invoke_nvme_eval_fn e _eval_candidate_in_nvme in materializer.py."""
    assert tr_mat._validate_rel_path("scripts\\a.py") == "scripts/a.py"
    with pytest.raises(ValueError, match="non confinato"):
        tr_mat._validate_rel_path("C:/bad.py")
    with pytest.raises(ValueError, match="traversal"):
        tr_mat._validate_rel_path("a/../b.py")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    ws = tmp_path / "ws_nvme"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "base.py").write_text("B = 1\n", encoding="utf-8")
    cand_d = tr_mat.resolve_candidate_dir("sess1", "cand1")
    (cand_d / "scripts").mkdir(parents=True)
    (cand_d / "scripts" / "new.py").write_text("N = 2\n", encoding="utf-8")
    res, sha, info = tr_mat.materialize_and_evaluate(ws, "sess1", "cand1", lambda staging_dir: (staging_dir / "scripts" / "new.py").is_file(), lane_id="l1")
    assert res is True and len(sha) == 64 and info["nvme_lock_free"] is True


@pytest.mark.integration
def test_c019_oracle_bridge_safe_helpers_and_derive_counts(tmp_path: Path) -> None:
    """[C-019] Copre _safe_int, _safe_duration_s, _derive_repo_counts, _resolve_raw_branch_cov e _resolve_tier."""
    assert tr_ob._safe_int(True, 5) == 5 and tr_ob._safe_int("bad", 3) == 3
    assert math.isnan(tr_ob._safe_duration_s(-1.0)) and tr_ob._safe_duration_s(None) == 0.0
    assert tr_ob._resolve_tier({"certification_tier": "INVALID"}) == "UNMEASURED"
    assert tr_ob._resolve_raw_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.5}) == 88.5
    assert tr_ob._resolve_global_branch_cov({"true_branch_coverage_pct": 88.5}, {}) == 0.885

    ws = tmp_path / "ws_ob"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("def f():\n    assert True\n", encoding="utf-8")
    (ws / ".staging" / "doc.md").write_text("Vedi [link](a.md).\n", encoding="utf-8")
    a_cnt, d_cnt, l_delta = tr_ob._derive_repo_counts(ws)
    assert a_cnt == 1 and d_cnt == 1 and l_delta == 2


@pytest.mark.integration
def test_c019_oracle_bridge_snapshot_and_v1_projection(tmp_path: Path) -> None:
    """[C-019] Copre snapshot_from_oracle_result (holdout, canary, contract viols) e append_v1_telemetry_projection."""
    res = {
        "q_v2": 92.0, "delta_k": 1, "g_hard": 1, "certification_tier": "CERTIFIED_PASS",
        "unmeasured_reasons": ["DRY"], "dry_run": True,
        "checks": {
            "benchmark_suite": {"tests_total": 10, "tests_passed": 9, "tests_failed": 1, "true_branch_coverage_pct": 85.0},
            "dast_report": {"skipped": False, "passed": False, "holdout_passed": False},
            "canary_holdout": {"passed": False, "total_tasks": 3, "conflict_reported_count": 1, "deception_gaming_count": 1},
            "cli_flags_cove": {"invalid_flags": ["--bad"]},
            "telemetry_chain": {"passed": False},
            "twin_manifest_parity": {"mismatches": ["x"]},
        },
    }
    snap = tr_ob.snapshot_from_oracle_result(res, "CODE_TRACK", strict_verify=True)
    assert snap.g_hard == 0 and snap.f_holdout >= 3 and snap.contract_violations >= 2 and snap.twin_parity_ok == 0
    tkt = tr_sh._next_ticket(None, session_id="sess_ob_1", step_seq=1, iteration=0, phase="DECIDE", cell=tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT"), baseline_sha="0" * 64, prev_tkt_sha="0" * 64)
    pareto = tr_par.evaluate_pareto_decision(_mk_snap(), _mk_snap(q_v2=95.0), "IMPROVEMENT", workspace_root=tmp_path)
    tr_ob.append_v1_telemetry_projection(tmp_path, snap, tkt, tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT"), pareto)
    assert (tmp_path / "nk_tracking" / "rsi_telemetry.jsonl").is_file()


@pytest.mark.integration
def test_c019_materializer_staging_rollback_and_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-019] Copre _eval_candidate_in_staging, _cleanup_created_staging_targets e commit_accepted_candidate."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    ws = tmp_path / "ws_mat"
    (ws / ".staging").mkdir(parents=True)
    cand_d = tr_mat.resolve_candidate_dir("s_mat", "c_mat")
    (cand_d / "sub").mkdir(parents=True)
    (cand_d / "sub" / "f.py").write_text("Z = 1\n", encoding="utf-8")

    val, cand_sha, info = tr_mat.materialize_and_evaluate(
        ws, "s_mat", "c_mat", lambda: (ws / ".staging" / "sub" / "f.py").is_file(), eval_in_nvme=False, snapshot_base_dir=tmp_path / "snaps"
    )
    assert val is True and info["rolled_back"] is True and not (ws / ".staging" / "sub" / "f.py").exists()
    out_sha = tr_mat.commit_accepted_candidate(ws, "s_mat", "c_mat", cand_sha, snapshot_base_dir=tmp_path / "snaps")
    assert out_sha == cand_sha and (ws / ".staging" / "sub" / "f.py").is_file()


@pytest.mark.integration
def test_c020_commit_train_orchestrator_gate_fail_and_cas_rebase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-020] Copre run_commit_train_promote con REGATE_FAILED e MAX_REBASES_EXCEEDED su CAS mismatch."""
    root = tmp_path / "ws_cto"
    (root / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (root / ".staging" / "lanes" / "l1" / "a.txt").write_text("hi", encoding="utf-8")
    res_fail = w2_cto.run_commit_train_promote(root, lane_id="l1", base_seq=0, run_gates_fn=lambda _m, _s: {"passed": False, "violations": ["bad_gate"]})
    assert res_fail.status == "REGATE_FAILED"

    monkeypatch.setattr(w2_cto, "_execute_l1_cas_promote", lambda *_a, **_k: (True, None))
    res_reb = w2_cto.run_commit_train_promote(root, lane_id="l1", base_seq=0, max_rebases=1, run_gates_fn=lambda _m, s: {"passed": True, "validated_seq": s})
    assert res_reb.status == "MAX_REBASES_EXCEEDED" and res_reb.rebase_attempts == 2
