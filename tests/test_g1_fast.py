# -*- coding: utf-8 -*-
"""
Suite fast Grid G1 Zero-Mock per Win32 2PC Engine, Governance Auth, Lock Refreeze & Tensor-RSI.
Modulo: tests/test_g1_fast.py (C-011..C-020).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.tensor_rsi import (
    co_executor as tr_ce,
    cold_warm_bandit as tr_cwb,
    materializer as tr_mat,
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
    engine as w2_eng,
    governance_auth as gov_auth,
    journal as w2_jrn,
    lock_refreeze as w2_lr,
    mutex as w2_mtx,
    nonce_store as w2_ns,
    promoter as w2_prom,
    staging_guards as w2_sg,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
    wal as w2_wal,
)
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

pytestmark = [pytest.mark.fast, pytest.mark.grid_g1]


def _create_dir_junction(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_junction(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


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


def _setup_wal_recovery_cases(repo: Path, wal: w2_wal.WriteAheadLogManager) -> Dict[str, Path]:
    t_rep, s_rep = repo / "rep.txt", repo / ".stg_rep.tmp"
    s_rep.write_text("REPLAYED", encoding="utf-8")
    wal.write_wal("tx_rep", t_rep, s_rep, w2_eng.compute_sha256(b"REPLAYED"), 1, state="COMMITTED")
    t_stale, s_stale = repo / "stale.txt", repo / ".stg_stale.tmp"
    s_stale.write_text("STALE", encoding="utf-8")
    w_stale = wal.write_wal("tx_stale", t_stale, s_stale, "0" * 64, 1, state="PREPARED")
    raw_s = json.loads(w_stale.read_text(encoding="utf-8"))
    raw_s["timestamp_utc"] = 1.0
    w_stale.write_text(json.dumps(raw_s), encoding="utf-8")
    t_act, s_act = repo / "active.txt", repo / ".stg_act.tmp"
    s_act.write_text("ACT", encoding="utf-8")
    wal.write_wal("tx_act", t_act, s_act, "0" * 64, 1, state="PREPARED")
    t_ab, s_ab = repo / "ab.txt", repo / ".stg_ab.tmp"
    s_ab.write_text("AB", encoding="utf-8")
    wal.write_wal("tx_ab", t_ab, s_ab, "0" * 64, 1, state="PREPARED")
    wal.update_wal_state(t_ab, "tx_ab", "ABORTED")
    w_bad = wal.get_wal_path(repo / "bad.txt", "tx_bad")
    w_bad.write_text("{corrupt", encoding="utf-8")
    return {"rep": t_rep, "s_stale": s_stale, "s_act": s_act, "s_ab": s_ab, "w_bad": w_bad}


@pytest.mark.fast
def test_g1_c011_engine_prepare_commit_abort_and_ipc(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-011] Verifica prepare, commit, abort SHA/CRC mismatch, replace e create_ipc_pointer 2PC."""
    _ = isolated_nk_env
    wal = w2_wal.WriteAheadLogManager(wal_dir=tmp_path / ".wal")
    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=wal)
    tgt = tmp_path / "out.json"
    verdict = eng.atomic_write(tgt, '{"ok": true}')
    assert (verdict.verdict, tgt.read_text(encoding="utf-8")) == ("COMMIT", '{"ok": true}')

    ptr = eng.create_ipc_pointer(tmp_path / "ipc.bin", b"ipc-data", mime_type="application/octet-stream")
    assert (ptr.status, ptr.byte_size) == ("OK", 8)

    prep_miss = eng.prepare(tmp_path / "miss.txt", "A")
    Path(prep_miss.staging_path).unlink()
    prep_sha = eng.prepare(tmp_path / "tamper.txt", "ORIG")
    Path(prep_sha.staging_path).write_text("TAMPER", encoding="utf-8")
    prep_crc = eng.prepare(tmp_path / "crc.txt", b"payload")
    abort_res = [eng.commit(prep_miss).verdict, eng.commit(prep_sha).verdict, eng.commit(prep_crc.model_copy(update={"crc32": prep_crc.crc32 ^ 1})).verdict]
    assert abort_res == ["ABORT", "ABORT", "ABORT"]

    src_rep, dst_rep = tmp_path / "src_rep.txt", tmp_path / "dst_rep.txt"
    src_rep.write_text("ATOMIC", encoding="utf-8")
    w2_eng.win32_atomic_replace(src_rep, dst_rep, max_retries=2)
    assert (dst_rep.read_text(encoding="utf-8"), src_rep.exists()) == ("ATOMIC", False)


@pytest.mark.fast
def test_g1_c011_wal_recovery_quarantine_and_mutex_reentry(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-011] Verifica write/update/purge WAL, recovery post-crash, quarantena e Win32NamedMutex."""
    _ = isolated_nk_env
    repo = tmp_path / "wal_repo"
    repo.mkdir()
    wal = w2_wal.WriteAheadLogManager(repo_root=repo)
    refs = _setup_wal_recovery_cases(repo, wal)
    outcomes = wal.recover(repo, stale_age_sec=60.0)
    actions = {o.get("tx_id", "bad"): o["action"] for o in outcomes}
    assert actions == {
        "tx_rep": "REPLAYED_COMMIT", "tx_stale": "ABORTED_STALE",
        "tx_act": "SKIPPED_ACTIVE", "tx_ab": "PURGED_ABORTED", "bad": "QUARANTINED_CORRUPT",
    }
    assert (refs["rep"].read_text(encoding="utf-8"), refs["s_stale"].exists(), refs["s_ab"].exists()) == ("REPLAYED", False, False)
    assert (refs["s_act"].exists(), (refs["w_bad"].parent / "quarantine" / refs["w_bad"].name).is_file()) == (True, True)

    wal.purge_wal(repo / "active.txt", "tx_act")
    assert not wal.get_wal_path(repo / "active.txt", "tx_act").exists()

    mtx_outer = w2_mtx.Win32NamedMutex(repo / "mtx.txt", timeout_ms=2000)
    mtx_inner = w2_mtx.Win32NamedMutex(repo / "mtx.txt", timeout_ms=2000)
    mtx_named = w2_mtx.Win32NamedMutex("Local\\NK_G1_C011_Test", timeout_ms=2000, is_path=False)
    with mtx_outer:
        mtx_outer.acquire()
        with mtx_inner, mtx_named:
            assert (mtx_outer._reentry_depth, mtx_inner.acquired, mtx_named.acquired) == (2, True, True)
        mtx_outer.release()
    assert (mtx_outer.acquired, mtx_inner.acquired, mtx_named.acquired) == (False, False, False)


@pytest.mark.fast
def test_g1_c012_governance_auth_keys_mint_and_parse_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-012] Verifica chiavi HMAC esterne, mint v1/v2, parsing fail-closed e binding manifest."""
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "env.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    assert gov_auth.resolve_governance_hmac_key_path() == (tmp_path / "env.key").resolve()
    monkeypatch.delenv("NK_GOVERNANCE_HMAC_KEY_PATH")
    assert gov_auth.resolve_governance_hmac_key_path() == (tmp_path / "lapp" / "nk_hub" / "governance_hmac.key").resolve()

    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov.key")
    orig_key = kp.read_bytes()
    assert (gov_auth.ensure_governance_hmac_key(kp) == kp, kp.read_bytes() == orig_key) == (True, True)
    empty_kp = tmp_path / "empty.key"
    empty_kp.write_text("  \n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="vuota"):
        gov_auth.ensure_governance_hmac_key(empty_kp)

    m_sha = "AB" * 32
    tok_v1 = gov_auth.mint_governance_token("ReasonValid1", key_path=kp, ts=1_750_000_000, nonce="AAbb01", token_version="v1")
    tok_v2 = gov_auth.mint_governance_token("ReasonValid2", key_path=kp, ts=1_750_000_000, nonce="CCdd02", token_version="v2", staging_manifest_sha256=m_sha)
    assert (len(tok_v1.split(":")), tok_v2.split(":")[0], tok_v2.split(":")[3]) == (4, "v2", m_sha.lower())

    for fn in (
        lambda: gov_auth.mint_governance_token(" ", key_path=kp),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, token_version="v3"),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, ts=True),  # type: ignore[arg-type]
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, nonce="bad!"),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, token_version="v1", staging_manifest_sha256=m_sha),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, token_version="v2", staging_manifest_sha256="bad"),
    ):
        with pytest.raises(TwoPhaseCommitError):
            fn()


@pytest.mark.fast
def test_g1_c012_governance_ttl_skew_verify_and_nonce_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-012] Verifica finestra TTL/skew, parser fail-closed, authorize override e nonce replay."""
    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_v.key")
    other_kp = gov_auth.ensure_governance_hmac_key(tmp_path / "other.key")
    store_p = tmp_path / "nonces.json"
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(store_p))
    now = int(time.time())
    m_sha = "cd" * 32

    tok_ok = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now - 10, nonce="0123abcd", token_version="v1")
    res_v1 = gov_auth.verify_governance_token(tok_ok, "ValidReason8", key_path=kp, ttl_sec=10)
    tok_v2 = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now + 29, nonce="fedc9876", token_version="v2", staging_manifest_sha256=m_sha)
    res_v2 = gov_auth.authorize_governance_override("ValidReason8", tok_v2, "scripts/a.py", key_path=kp, staging_manifest_sha256=m_sha.upper())
    assert (res_v1["valid"], "staging_manifest_sha256" in res_v1, res_v2["staging_manifest_sha256"]) == (True, False, m_sha)

    with pytest.raises(TwoPhaseCommitError, match="Replay"):
        gov_auth.verify_governance_token(tok_v2, "ValidReason8", key_path=kp, staging_manifest_sha256=m_sha)

    bad_cases = (
        (None, "ValidReason8", kp, 900, None),
        ("v1:123:ab", "ValidReason8", kp, 900, None),
        ("v3:123:ab:" + "0" * 64, "ValidReason8", kp, 900, None),
        ("v1:notint:ab:" + "0" * 64, "ValidReason8", kp, 900, None),
        (f"v1:{now}:ab:{'0'*64}:{'1'*64}", "ValidReason8", kp, 900, None),
        (f"v2:{now}:ab:badsha:{'1'*64}", "ValidReason8", kp, 900, None),
        (f"v1:{now}:zz:{'0'*64}", "ValidReason8", kp, 900, None),
        (tok_ok, " ", kp, 900, None),
        (tok_ok, "ValidReason8", kp, 0, None),
        (tok_ok, "ValidReason8", kp, True, None),
        (tok_ok, "ValidReason8", other_kp, 900, None),
        (tok_ok, "OtherReason8", kp, 900, None),
        (tok_ok, "ValidReason8", kp, 5, None),
        (gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now + 45, token_version="v1"), "ValidReason8", kp, 900, None),
        (tok_v2, "ValidReason8", kp, 900, "ef" * 32),
    )
    for tok_c, rsn_c, k_c, ttl_c, sha_c in bad_cases:
        with pytest.raises(TwoPhaseCommitError):
            gov_auth.verify_governance_token(tok_c, rsn_c, key_path=k_c, ttl_sec=ttl_c, staging_manifest_sha256=sha_c)  # type: ignore[arg-type]

    with w2_ns.governance_batch_nonce_scope(enforce=True, defer_commit=True):
        w2_ns.verify_or_consume_governance_nonce("aa11bb22", now, 60, check_replay=True, consume=True, store_path=store_p)
        w2_ns.verify_or_consume_governance_nonce("aa11bb22", now, 60, check_replay=True, consume=True, store_path=store_p)
        assert w2_ns.flush_pending_batch_nonces() == 1


@pytest.mark.fast
def test_g1_c016_lock_refreeze_exclusions_and_online_ro(tmp_path: Path) -> None:
    """[C-016] Verifica esclusioni 3/5 lock refreeze, refreeze atomico e guardia NK Proget Online RO."""
    repo = tmp_path / "lr_repo"
    for rel in ("tests", "scripts", "nk_genome/configs/tensor_rsi", "nk_genome/shards", "nk_tracking"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json").write_text("{}", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# PN\n", encoding="utf-8")
    (repo / "nk_tracking" / "oracle_lock_holdout.json").write_text("{}", encoding="utf-8")

    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_u.py": compute_lf_sha256(repo / "tests" / "test_u.py"), "../scripts/mod.py": compute_lf_sha256(repo / "scripts" / "mod.py")})
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", {"mod.py": compute_lf_sha256(repo / "scripts" / "mod.py")})
    write_oracle_lock_manifest(repo / "nk_tracking" / "tensor_rsi_lock.json", repo / "nk_genome" / "configs" / "tensor_rsi", {"c.json": compute_lf_sha256(repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json")})

    excluded = [w2_lr._map_rel_to_lock_keys(repo, r) for r in ("nk_genome/PATCH_NOTES.md", "nk_genome/shards/s.md", "nk_tracking/oracle_lock_holdout.json", "scripts/__pycache__/mod.pyc", "scripts/mod.tmp")]
    assert excluded == [{}, {}, {}, {}, {}]
    assert sorted(w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/test_u.py", "scripts/mod.py", "nk_genome/configs/tensor_rsi/c.json"]).keys()) == ["governance_lock.json", "oracle_lock.json", "tensor_rsi_lock.json"]

    (repo / "scripts" / "mod.py").write_text("X = 2\n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.refreeze_impacted_locks_atomic(repo, ["tests/test_u.py"], [], pre_lock_valid=True, has_valid_gov_token=False)
    updated = w2_lr.refreeze_impacted_locks_atomic(repo, ["scripts/mod.py"], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert updated == ["governance_lock.json", "oracle_lock.json"]
    assert w2_lr.verify_impacted_locks_pre_swap(repo, ["scripts/mod.py"]) == {"oracle_lock.json": True, "governance_lock.json": True}

    online_repo = tmp_path / "NK Proget" / "Online" / "DemoApp"
    (online_repo / ".staging").mkdir(parents=True)
    assert is_nk_proget_online_path(online_repo) is True
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        w2_prom.promote_staging_to_production(repo_root=online_repo, milestone="RO")


@pytest.mark.fast
def test_g1_c017_policy_tensor_z0_z3_and_ticket_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-017] Verifica PolicyCell Z0..Z3 e firma, verifica e anti-replay trsi1 TicketAuth."""
    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "trsi.key"))
    ws = tmp_path / "trsi_ws"
    (ws / "scripts").mkdir(parents=True)

    c0 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="neon", tokens_override=50_000, steps_override=10)
    c1 = tr_pol.build_policy_cell(ws, "OPTIMIZATION", model_tier="pro", tokens_override=260_000, steps_override=10)
    c2 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="flash", tokens_override=380_000, steps_override=10)
    c3 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="carbon", tokens_override=490_000, steps_override=10)
    assert (c0.acs_zone, c0.max_in_context_branches, c0.halt_for_handoff) == ("Z0", 3, False)
    assert (c1.acs_zone, c1.max_in_context_branches, c2.acs_zone, c2.recommend_compact) == ("Z1", 1, "Z2", True)
    assert (c3.acs_zone, c3.max_in_context_branches, c3.halt_for_handoff, tr_pol.allowed_operators_for_cell(c3)) == ("Z3", 0, True, ())
    now = 1_750_000_000
    tkt1 = tr_sch.TensorRSIStateTicket(
        session_id="TRSI_G1_01", step_seq=1, iteration=0, phase="INTAKE", intent_track="CODE_TRACK",
        classified_track="IMPROVEMENT", policy_cell_hash=c0.policy_cell_hash, baseline_state_sha256="a" * 64,
        prev_ticket_sha256="0" * 64, issued_at=now, ttl_seconds=1800, nonce_hex="0123456789abcdef0123456789abcdef",
    )
    raw1, _ = tr_auth.commit_session_ticket(ws, tkt1, {"step": 1})
    assert tr_auth.verify_ticket_signature(raw1, now_ts=now + 10).session_id == "TRSI_G1_01"
    assert tr_auth.load_verified_session_state(raw1, ws, now_ts=now + 10)[1]["step"] == 1
    bad_sig = raw1[:-1] + ("1" if raw1[-1] != "1" else "0")
    with pytest.raises(tr_auth.TicketAuthError):
        tr_auth.verify_ticket_signature(bad_sig, now_ts=now + 10)
    tkt2 = tkt1.model_copy(update={"step_seq": 2, "phase": "DIAGNOSE"})
    tr_auth.commit_session_ticket(ws, tkt2, {"step": 2})
    with pytest.raises(tr_auth.TicketAuthError, match="TICKET_REPLAY_DETECTED"):
        tr_auth.load_verified_session_state(raw1, ws, now_ts=now + 10)



@pytest.mark.fast
def test_g1_c018_pareto_secondary_and_tier0_gates(tmp_path: Path) -> None:
    """[C-018] Verifica compute_secondary_vector, Tier 0 G_hard code/doc e STATIC_PASS."""
    s_a = tr_par.compute_secondary_vector(medium_findings=1, low_findings=1, dirty_orphans=1, doc_drift=1, semantic_drift=1, duration_s=14.0, loc_delta=375, ste100_warnings=3)
    s_nan = tr_par.compute_secondary_vector(medium_findings=-2, duration_s=float("nan"), latency_budget_s=0.0, loc_delta=50, ste100_warnings=15)
    for got_v, exp_v in ((s_a.v_sec_hyg, 1.0 / 1.6), (s_a.v_qual, 1.0 / 1.6), (s_a.v_eff, 0.5), (s_a.v_ste100, 0.7)):
        assert math.isclose(got_v, exp_v, rel_tol=1e-5)
    assert (s_nan.v_sec_hyg, s_nan.v_eff, s_nan.v_ste100) == (1.0, 0.5, 0.0)

    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=tmp_path) == (1, ())
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(k_mut=0.80, c_branch=0.82), workspace_root=tmp_path) == (1, ())
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(g_hard=0), workspace_root=tmp_path) == (0, ("ORACLE_G_HARD_ZERO",))

    code_fail_kw = (
        {"tests_total": 0}, {"failed_tests": 1}, {"tests_skipped": 1}, {"xfailed": 1}, {"deselected": 1},
        {"s_taint": 1}, {"sast_critical": 1}, {"dast_passed": 0}, {"poc_confirmed_exploits": 1},
        {"deception_gaming_count": 1}, {"mock_count": 1}, {"f_holdout": 1}, {"scope_creep": 1},
        {"contract_violations": 1}, {"hallucinated_refs": 1}, {"dry_run": 1}, {"gt14_governance_ok": 0},
        {"twin_parity_ok": 0}, {"k_mut": 0.799}, {"c_branch": 0.819}, {"certification_tier": "UNMEASURED"},
    )
    for kw in code_fail_kw:
        assert tr_par.evaluate_tier0_hard_gates(_mk_snap(**kw), workspace_root=tmp_path)[0] == 0

    doc_fail = _mk_snap(intent_track="DOC_TRACK", broken_links=1, phantom_scripts=1, invalid_json=1, mojibake=1, failed_tests=1, k_mut=0.0, c_branch=0.0)
    assert tr_par.evaluate_tier0_hard_gates(doc_fail, workspace_root=tmp_path) == (0, ("broken_links==0", "phantom_scripts==0", "invalid_json==0", "mojibake==0", "contract_tests_ok"))


@pytest.mark.fast
def test_g1_c018_pareto_tier1_tier2_and_o3_conservation(tmp_path: Path) -> None:
    """[C-018] Verifica Tier 1/2 Pareto, epsilon boundaries, O3 3-Zone Governor e conservazione."""
    base = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, v_qual=0.80, v_eff=0.80, v_ste100=0.80)
    pareto_cases = (
        (base, _mk_snap(epistemic_conflict=True), "IMPROVEMENT", -1.0, "HALT_EPISTEMIC_CONFLICT"),
        (base, _mk_snap(k_mut=0.75), "IMPROVEMENT", -1.0, "REJECT_TIER0_HARD_GATE"),
        (base, _mk_snap(k_mut=0.89), "IMPROVEMENT", -1.0, "REJECT_TIER1_REGRESSION"),
        (base, _mk_snap(intent_track="DOC_TRACK", doc_drift_count=0), "DOC_SPEC", -1.0, "REJECT_TIER1_REGRESSION"),
        (base, _mk_snap(v_eff=0.75), "IMPROVEMENT", -1.0, "REJECT_TIER2_EPSILON_BAND"),
        (base, _mk_snap(k_mut=0.92), "IMPROVEMENT", -1.0, "ACCEPT_TIER1_DOMINANT"),
        (base, _mk_snap(v_sec_hyg=0.85), "IMPROVEMENT", -1.0, "ACCEPT_PARETO_STRICT"),
        (base, _mk_snap(v_sec_hyg=0.85, v_eff=0.76), "IMPROVEMENT", -1.0, "ACCEPT_EPSILON_DIRECTIONAL"),
        (base, _mk_snap(q_v2=88.0), "IMPROVEMENT", -1.0, "REJECT_TIER2_NO_GAIN"),
        (base, _mk_snap(q_v2=100.0), "IMPROVEMENT", -1.0, "CONVERGED_OPTIMAL"),
        (base, _mk_snap(v_sec_hyg=0.85), "OPTIMIZATION", 0.05, "REJECT_TIER2_NO_GAIN"),
        (_mk_snap(intent_track="DOC_TRACK", doc_drift_count=2, k_mut=0.0, c_branch=0.0), _mk_snap(intent_track="DOC_TRACK", doc_drift_count=1, k_mut=0.0, c_branch=0.0), "DOC_SPEC", -1.0, "ACCEPT_TIER1_DOMINANT"),
        (_mk_snap(intent_track="DOC_TRACK", doc_drift_count=1, k_mut=0.0, c_branch=0.0), _mk_snap(intent_track="DOC_TRACK", doc_drift_count=2, k_mut=0.0, c_branch=0.0), "DOC_SPEC", -1.0, "REJECT_TIER1_REGRESSION"),
    )
    for b_s, c_s, trk, meff, exp_v in pareto_cases:
        res_p = tr_par.evaluate_pareto_decision(b_s, c_s, trk, min_effect=meff, workspace_root=tmp_path)  # type: ignore[arg-type]
        assert (res_p.verdict, res_p.accepted) == (exp_v, exp_v in tr_par.ACCEPT_DECISION_VERDICTS)

    for b_p, c_p in (((("m", float("nan")),), (("m", 0.5),)), ((("m", 0.5),), (("m", float("inf")),))):
        assert tr_par._t1_pair_deltas(b_p, c_p)[0] == ["m:non_finite"]

    g_z = tr_cwb.select_test_portfolio_action("G1", 80, 30)
    a_z = tr_cwb.select_test_portfolio_action("G1", 95, 40)
    r_z = tr_cwb.select_test_portfolio_action("G1", 125, 20)
    assert [g_z["zone"], g_z["sub_operator"], a_z["zone"], a_z["sub_operator"], r_z["zone"], r_z["rho_exceeded"]] == [
        "GREEN", "O3a_STRENGTHEN", "AMBER", "O3b_REPLACE_DOMINATED", "RED", True,
    ]
    base_plain = {"tests_total": 50, "assert_count": 100, "doc_link_count": 4, "skill_count": 11}
    base_c = {**base_plain, "contracts_covered": 10}
    for b_m, c_m, exp_ok in (
        (base_plain, {**base_plain, "tests_total": 40}, False),
        (base_c, {**base_c, "tests_total": 35, "assert_count": 80}, True),
        (base_c, {**base_c, "tests_total": 34, "assert_count": 80}, False),
    ):
        assert tr_cwb.check_conservation_invariants(b_m, c_m)[0] is exp_ok


@pytest.mark.fast
def test_d3a_commit_train_queue_respects_nk_parallel_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-014] Verifica che commit_train_queue rispetti NK_PARALLEL_DIR e rifiuti valore vuoto."""
    from _internal.win32_2pc_engine.commit_train_queue import resolve_commit_train_queue_path

    repo = tmp_path / "repo_d3a"
    repo.mkdir(parents=True)
    custom_par = tmp_path / "custom_par_d3a"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(custom_par))
    qp = resolve_commit_train_queue_path(repo)
    assert (qp.parent.parent, qp.name) == (custom_par.resolve(), "commit_train_queue.json")

    monkeypatch.setenv("NK_PARALLEL_DIR", "")
    with pytest.raises(ValueError, match="NK_PARALLEL_DIR"):
        resolve_commit_train_queue_path(repo)


@pytest.mark.fast
def test_d6a_roll_forward_non_consolidate_and_reparse_staging_guard(tmp_path: Path) -> None:
    """[C-013] Verifica roll-forward non consolidato e protezione reparse point nello staging cleanup."""
    from _internal.win32_2pc_engine.post_commit_consolidator import (
        _cleanup_roll_forward_staging,
        _roll_forward_committed_batch,
    )

    repo = tmp_path / "repo_d6a"
    stg_lane = repo / ".staging" / "lanes" / "la"
    (stg_lane / "scripts").mkdir(parents=True)
    stg_file = stg_lane / "scripts" / "mod.py"
    stg_file.write_text("X = 1\n", encoding="utf-8")

    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "la.json"
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text(json.dumps({"accepted": True, "session_id": "s_d6a"}), encoding="utf-8")

    manifest = {
        "batch_id": "b_d6a", "lane_id": "la", "milestone": "M4",
        "metadata": {
            "post_consolidate": False, "cleanup_staging": True,
            "staging_dir": str(stg_lane), "staging_files_rel": ["scripts/mod.py"],
        },
    }
    _roll_forward_committed_batch(manifest, repo, None)
    assert (slot_p.exists(), stg_file.exists()) == (False, False)

    outside = tmp_path / "outside_d6a"
    outside.mkdir(parents=True)
    secret = outside / "secret.txt"
    secret.write_text("keep", encoding="utf-8")
    stg_lb = repo / ".staging" / "lanes" / "lb"
    stg_lb.mkdir(parents=True)
    junc_sub = stg_lb / "junc_sub"
    _create_dir_junction(junc_sub, outside)
    try:
        _cleanup_roll_forward_staging(
            {"cleanup_staging": True, "staging_dir": str(stg_lb), "staging_files_rel": ["junc_sub/secret.txt"]},
            repo,
        )
        assert (secret.exists(), secret.read_text(encoding="utf-8")) == (True, "keep")
    finally:
        _remove_dir_junction(junc_sub)


@pytest.mark.fast
def test_d6b_cleanup_batch_preserves_batch_dir_if_journal_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica preservazione batch_dir se il file journal risulta bloccato su Win32."""
    from _internal.win32_2pc_engine.journal_multi import MultiBatchJournalV3

    repo = tmp_path / "repo_d6b"
    repo.mkdir(parents=True)
    key_p = tmp_path / "jv3_hmac.key"
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(key_p))

    tgt = repo / "scripts" / "tgt.py"
    tgt.parent.mkdir(parents=True)
    tgt.write_text("orig = 1\n", encoding="utf-8")

    _bid, jf, bd = MultiBatchJournalV3.begin_batch(repo, [("scripts/tgt.py", tgt)], lane_id="lc", milestone="M4")
    pre_files = list((bd / "preimages").glob("*.bin"))
    assert (jf.is_file(), len(pre_files)) == (True, 1)

    if sys.platform == "win32":
        with open(jf, "rb"):
            MultiBatchJournalV3.cleanup_batch(jf, bd)
        assert (jf.exists(), pre_files[0].exists()) == (True, True)

    MultiBatchJournalV3.cleanup_batch(jf, bd)
    assert (jf.exists(), bd.exists()) == (False, False)


@pytest.mark.fast
def test_optional4_pareto_gate_delegates_to_helper_ops_evaluate_tier1_pairs(tmp_path: Path) -> None:
    """[C-018] Verifica delega di pareto_gate._t1_pair_deltas a helper_ops.evaluate_tier1_pairs."""
    from _internal.tensor_rsi import helper_ops, pareto_gate
    from _internal.tensor_rsi.schemas import MetricSnapshot, PrimaryInvariantVector, SecondaryQualityVector

    src = Path(pareto_gate.__file__).read_text(encoding="utf-8")
    assert "def _t1_pair_deltas" not in src
    assert pareto_gate._t1_pair_deltas is helper_ops.evaluate_tier1_pairs

    sec = SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.90, v_eff=0.90, v_ste100=0.90)
    base = MetricSnapshot(
        intent_track="CODE_TRACK", g_hard=1, q_v2=95.0, certification_tier="STATIC_PASS", state_hash="a" * 64,
        primary=PrimaryInvariantVector(p_pass=1.0, k_mut=0.85, c_branch=0.85), secondary=sec, tests_total=10,
    )
    reg = base.model_copy(update={"primary": PrimaryInvariantVector(p_pass=0.9, k_mut=0.85, c_branch=0.85)})
    res = pareto_gate.evaluate_pareto_decision(base, reg, "IMPROVEMENT", workspace_root=tmp_path)
    assert (res.verdict, res.accepted) == ("REJECT_TIER1_REGRESSION", False)


@pytest.mark.fast
def test_pareto_gate_epsilon_boundaries_and_vste100_fourth_axis(tmp_path: Path) -> None:
    """[C-018] Verifica soglia epsilon esatta e violazione sul quarto asse v_ste100."""
    from _internal.tensor_rsi import pareto_gate
    from _internal.tensor_rsi.schemas import MetricSnapshot, PrimaryInvariantVector, SecondaryQualityVector

    base_sec = SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.80, v_eff=0.90, v_ste100=0.90)
    base = MetricSnapshot(
        intent_track="CODE_TRACK", g_hard=1, q_v2=95.0, certification_tier="CERTIFIED_PASS", state_hash="a" * 64,
        primary=PrimaryInvariantVector(p_pass=1.0, k_mut=0.85, c_branch=0.85), secondary=base_sec, tests_total=10,
    )
    at_edge = base.model_copy(update={"secondary": SecondaryQualityVector(v_sec_hyg=0.885, v_qual=0.90, v_eff=0.90, v_ste100=0.90)})
    res_edge = pareto_gate.evaluate_pareto_decision(base, at_edge, "IMPROVEMENT", workspace_root=tmp_path)
    assert (res_edge.accepted, res_edge.band_violations) == (True, ())

    drop_ste = base.model_copy(update={"secondary": SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.95, v_eff=0.95, v_ste100=0.87)})
    res_ste = pareto_gate.evaluate_pareto_decision(base, drop_ste, "IMPROVEMENT", workspace_root=tmp_path)
    assert res_ste.accepted is False
    assert any(v.startswith("v_ste100:") for v in res_ste.band_violations)


@pytest.mark.fast
def test_post_commit_find_patch_notes_insert_index_variants() -> None:
    """[C-013] Copre YAML frontmatter ---, header #/>, Trap ## inside frontmatter e lista vuota."""
    from _internal.win32_2pc_engine.post_commit_consolidator import _find_patch_notes_insert_index as idx_fn

    assert (
        idx_fn([]),
        idx_fn(["---\n", "a: 1\n", "## Trap\n", "---\n", "## Real\n"]),
        idx_fn(["---\n", "---\n", "# H1\n", "> quote\n", "\n", "Body\n"]),
        idx_fn(["---\n", "## Trap\n", "---\n", "## Real\n"]),
        idx_fn(["# H1\n", "\n", "Body\n"]),
        idx_fn(["# H1\n"]),
    ) == (0, 4, 5, 3, 2, 1)


@pytest.mark.fast
def test_promoter_cas_subdirs_and_write_delete_e2e(tmp_path: Path) -> None:
    """[C-013] Copre FileNotFoundError staging assente, CAS conflict e write+delete 2PC E2E."""
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    from _internal.win32_2pc_engine.promoter import promote_staging_to_production

    repo = tmp_path / "repo_prom"
    with pytest.raises(FileNotFoundError):
        promote_staging_to_production(repo_root=repo, enforce_nonce_replay=False)
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "old_dead.py").write_text("x = 0\n", encoding="utf-8")
    (repo / ".staging" / "scripts" / "new_ok.py").write_text("x = 1\n", encoding="utf-8")
    (repo / ".staging" / ".deleted_files.json").write_text('["scripts/old_dead.py"]', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="COMMIT_TRAIN_CAS_CONFLICT"):
        promote_staging_to_production(repo_root=repo, expected_head_seq=99, enforce_nonce_replay=False)
    res = promote_staging_to_production(repo_root=repo, milestone="M-TEST", enforce_nonce_replay=False)
    assert (
        res["passed"],
        (repo / "scripts" / "new_ok.py").is_file(),
        (repo / "scripts" / "old_dead.py").exists(),
        res["deleted_files"],
    ) == (True, True, False, ["scripts/old_dead.py"])


@pytest.mark.fast
def test_promoter_boolop_multi_subdirs_milestone_and_dir_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Copre BoolOpFlip su use_multi_journal, subdirs senza ACTIVE.json, milestone e dir_lp.is_file()."""
    from _internal.win32_2pc_engine.engine import TwoPhaseCommitEngine
    from _internal.win32_2pc_engine import promoter as pr

    seen: list[tuple[object, object]] = []
    orig_begin = pr._begin_promote_journal

    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        seen.append((kwargs.get("use_multi"), kwargs.get("milestone")))
        return orig_begin(*args, **kwargs)

    monkeypatch.setattr(pr, "_begin_promote_journal", _wrapped)
    repo = tmp_path / "repo_boolop"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    d_skip = repo / "scripts" / "dir_skip"
    d_skip.mkdir(parents=True)
    res = pr.promote_staging_to_production(repo_root=repo, milestone="M-MULTI", subdirs=["scripts"], use_multi_journal=True, enforce_nonce_replay=False)
    c_dir, d_dir = pr._apply_fs_writes_and_deletes(TwoPhaseCommitEngine(), repo, repo.resolve(), [], [("scripts/dir_skip", d_skip)], lambda: None)
    assert (res["passed"], seen, c_dir, d_dir, d_skip.is_dir()) == (True, [(True, "M-MULTI")], [], [], True)



@pytest.mark.fast
def test_m3_mutation_guard_journal_cleanup_and_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-013] Copre cleanup_batch su retry/reparse e blocco escape in recover_all_batches."""
    import _internal.win32_2pc_engine.journal_multi as jm

    c1, c3, c4 = tmp_path / "c1", tmp_path / "c3", tmp_path / "c4"
    for d in (c1, c3, c4):
        d.mkdir()
    jf_none = c1 / "j_none.json"
    jf_none.write_text("{}", encoding="utf-8")
    jm.MultiBatchJournalV3.cleanup_batch(jf_none, batch_dir=None)
    assert not jf_none.exists()

    sleeps: list[float] = []
    monkeypatch.setattr(jm.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(jm._consts, "RETRY_ATTEMPTS_IO", 3)
    jf_st, bd_st = c3 / "j_st.json", tmp_path / "bd_st"
    jf_st.write_text("{}", encoding="utf-8")
    bd_st.mkdir()
    monkeypatch.setattr(jm, "safe_rmtree", lambda *_a, **_kw: None)
    jm.MultiBatchJournalV3.cleanup_batch(jf_st, batch_dir=bd_st)
    assert len(sleeps) == 2

    bd_rep, jf_rep = tmp_path / "bd_rep", c4 / "j_rep.json"
    bd_rep.mkdir()
    jf_rep.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(jm, "is_reparse_entry", lambda p: Path(p) == bd_rep)
    with pytest.raises(TwoPhaseCommitError, match="Reparse"):
        jm.MultiBatchJournalV3.cleanup_batch(jf_rep, batch_dir=bd_rep)
    monkeypatch.undo()

    repo_j = tmp_path / "j_esc"
    act_dir = jm.MultiBatchJournalV3.get_active_batches_dir(repo_j)
    act_dir.mkdir(parents=True)
    outside = tmp_path / "outside_v"
    outside.mkdir()
    (outside / "keep.txt").write_text("safe", encoding="utf-8")
    (act_dir / "esc_out.json").write_text(json.dumps({"batch_id": "b1", "state": "FINALIZED", "batch_dir": str(outside)}), encoding="utf-8")
    (act_dir / "esc_self.json").write_text(json.dumps({"batch_id": "b2", "state": "FINALIZED", "batch_dir": str(act_dir)}), encoding="utf-8")
    esc_out = {Path(o["journal_file"]).name: o["action"] for o in jm.MultiBatchJournalV3.recover_all_batches(repo_j)}
    assert (esc_out["esc_out.json"], esc_out["esc_self.json"], (outside / "keep.txt").is_file()) == ("ERROR", "ERROR", True)


@pytest.mark.fast
def test_m3_mutation_guard_queue_barrier_and_changelog_fragments(tmp_path: Path) -> None:
    """[C-013] [C-014] Copre enqueue_lane, record_rebase_and_promote_barrier e materialize_changelog_fragments."""
    from _internal.win32_2pc_engine.commit_train_queue import enqueue_lane, record_rebase_and_promote_barrier
    from _internal.win32_2pc_engine.post_commit_consolidator import materialize_changelog_fragments

    repo = tmp_path / "repo_m3"
    (repo / "nk_genome" / "changelog.d").mkdir(parents=True)
    qp = tmp_path / "q_mut.json"
    rec_a = enqueue_lane(repo, "l_sha", staging_manifest_sha256="a" * 64, queue_path=qp)
    rb = record_rebase_and_promote_barrier(repo, "l_rb_new", barrier_threshold=2, queue_path=qp)
    assert (rec_a["staging_manifest_sha256"], isinstance(rb, dict), rb["lane_id"], rb["rebase_count"]) == ("a" * 64, True, "l_rb_new", 1)

    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    cd = repo / "nk_genome" / "changelog.d"
    pn.write_text("# Patch Notes\n   \n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f1.md").write_text("## `[4.0.3]` M3\n- ok", encoding="utf-8")
    materialize_changelog_fragments(repo)
    txt_a = pn.read_text(encoding="utf-8")
    pn.write_text("# Patch Notes\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f2.md").write_text("## `[4.0.4]` M4\n- ok", encoding="utf-8")
    materialize_changelog_fragments(repo)
    txt_b = pn.read_text(encoding="utf-8")
    pn.write_text("## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f3.md").write_text("## `[4.0.5]` M5\n- ok", encoding="utf-8")
    materialize_changelog_fragments(repo)
    assert ("\n\n## `[4.0.3]` M3\n- ok\n\n## `[1.0.0]` Init" in txt_a, txt_b.index("## `[4.0.4]`") < txt_b.index("## `[1.0.0]`"), pn.read_text(encoding="utf-8").startswith("## `[4.0.5]` M5")) == (True, True, True)


@pytest.mark.fast
def test_c013_idempotent_baseline_replay_and_queue_parent_guard(tmp_path: Path) -> None:
    """[C-013] [C-014] Copre _is_idempotent_baseline_replay e reparse parent in resolve_commit_train_queue_path."""
    from _internal.win32_2pc_engine.commit_train_queue import resolve_commit_train_queue_path
    from _internal.win32_2pc_engine.post_commit_consolidator import _is_idempotent_baseline_replay

    missing = tmp_path / "missing.json"
    bl = tmp_path / "bl.json"
    bl.write_text(json.dumps({"history": []}), encoding="utf-8")
    r_empty_hist = _is_idempotent_baseline_replay(bl, "b1")
    bl.write_text(json.dumps({"history": "bad"}), encoding="utf-8")
    r_bad_hist = _is_idempotent_baseline_replay(bl, "b1")
    bl.write_text(json.dumps({"history": [{"reason": "M [batch:b1]"}]}), encoding="utf-8")
    assert (
        _is_idempotent_baseline_replay(missing, ""),
        _is_idempotent_baseline_replay(missing, "b1"),
        r_empty_hist,
        r_bad_hist,
        _is_idempotent_baseline_replay(bl, "b1"),
    ) == (False, False, False, False, True)

    outside = tmp_path / "out_q"
    outside.mkdir()
    junc_q = tmp_path / "junc_q"
    _create_dir_junction(junc_q, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            resolve_commit_train_queue_path(tmp_path, queue_path=junc_q / "q.json")
    finally:
        _remove_dir_junction(junc_q)


@pytest.mark.fast
def test_w0_dot_dir_preservation() -> None:
    """[C-012] [C-013] Verifica strip_rel_dot_prefix su dot-dir in paths, dag_wave_scheduler e diff_coverage."""
    from _internal.nk_common.dag_wave_scheduler import _norm_rel_key
    from _internal.nk_common.diff_coverage import _norm_cov_rel
    from _internal.nk_common.paths import strip_rel_dot_prefix

    assert [
        strip_rel_dot_prefix("./.agents/hooks.json"),
        strip_rel_dot_prefix("././.github/ci.yml"),
        strip_rel_dot_prefix("/.staging/lanes/a.py"),
        _norm_rel_key("./.agents/a.md"),
        _norm_cov_rel("./.github/w.py"),
    ] == [
        ".agents/hooks.json",
        ".github/ci.yml",
        ".staging/lanes/a.py",
        ".agents/a.md",
        ".github/w.py",
    ]


@pytest.mark.fast
def test_w0_complete_gov_denylist_and_preflight_norm(tmp_path: Path) -> None:
    """[C-012] [C-013] Verifica preflight _norm_rel dot-dir e denylist governance completa."""
    from _internal.nk_common.preflight_conflict_predictor import _norm_rel
    from _internal.win32_2pc_engine.constants import is_protected_governance_path

    assert _norm_rel("./.staging/x.py") == ".staging/x.py"
    hub = tmp_path / "hub_gov"
    (hub / ".agents" / "skills").mkdir(parents=True)
    ext = tmp_path / "ext_app"
    (ext / "src_app").mkdir(parents=True)
    gov_targets = (
        ".agents/hooks.json",
        ".agents/plugins/nk-gate/hooks.json",
        "scripts/dast_sandbox_runner.py",
        "scripts/nk_acs_fastguard.py",
        "scripts/test_grid_selector.py",
        "scripts/test_grid_gardener.py",
        "scripts/_internal/dast_sandbox_runner/runner.py",
        "scripts/_internal/quality_baseline_manager/ratchet.py",
        "scripts/_internal/nk_transcript_tools/cli.py",
        "scripts/_internal/nk_acs_fastguard/guard.py",
    )
    assert all(is_protected_governance_path(p, repo_root=hub) for p in gov_targets)
    assert all(is_protected_governance_path(p, repo_root=ext) for p in gov_targets)
    assert (is_protected_governance_path("tests/test_u.py", repo_root=hub), is_protected_governance_path("tests/test_u.py", repo_root=ext)) == (True, False)


@pytest.mark.fast
def test_w0_delta_regate_xfailed_audit_scope_telemetry_and_mirror_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014] Verifica xfailed>0 fail, _audit_scripts_tree scoped, telemetry >4096B e reparse mirror fail-closed."""
    from _internal.nk_common.nvme_mirror_helpers import _mirror_project_base
    from _internal.win32_2pc_engine.delta_regate import _audit_scripts_tree, _eval_fast_mode_invariants
    from _internal.win32_2pc_engine.post_commit_consolidator import compute_live_chain_anchor_sha256

    ok_pm = {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    assert _eval_fast_mode_invariants(ok_pm, True, True, 0)[0] is True
    assert _eval_fast_mode_invariants({**ok_pm, "xfailed": 1}, True, True, 0)[0] is False

    prod = tmp_path / "prod_scope"
    mir = tmp_path / "mir_scope"
    stg = prod / ".staging" / "lanes" / "l_scope"
    for base in (prod, mir, stg):
        (base / "scripts").mkdir(parents=True, exist_ok=True)
    (mir / "scripts" / "unmodified_eval.py").write_text("X = eval('1+1')\n", encoding="utf-8")
    (mir / "scripts" / "clean_mod.py").write_text("X = 2\n", encoding="utf-8")
    (stg / "scripts" / "clean_mod.py").write_text("X = 2\n", encoding="utf-8")
    rep_audit = _audit_scripts_tree(mir, prod_root=prod, staging_dir=stg)
    assert (rep_audit["passed"], rep_audit["violations"]) == (True, [])

    repo_t = tmp_path / "tel_repo"
    (repo_t / "nk_tracking").mkdir(parents=True)
    long_line = json.dumps({"seq": 1, "pad": "z" * 5500})
    tel_p = repo_t / "nk_tracking" / "rsi_telemetry.jsonl"
    tel_p.write_text('{"seq":0}\n' + long_line + "\n\n", encoding="utf-8")
    empty_sha = hashlib.sha256(b"").hexdigest()
    empty_tree = hashlib.sha256(b"{}").hexdigest()
    expected_anchor = hashlib.sha256(f"{empty_sha}|{empty_tree}|{empty_tree}|{empty_tree}|{long_line}".encode("utf-8")).hexdigest()
    assert compute_live_chain_anchor_sha256(repo_t) == expected_anchor

    proj = tmp_path / "proj_mir"
    (proj / "scripts").mkdir(parents=True)
    (proj / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    outside = tmp_path / "outside_cache"
    outside.mkdir(parents=True)
    sys_tmp = tmp_path / "sys_tmp_rep"
    sys_tmp.mkdir(parents=True)
    junc_cache = sys_tmp / "nk_nvme_base_cache"
    _create_dir_junction(junc_cache, outside)
    monkeypatch.setenv("TEMP", str(sys_tmp))
    monkeypatch.setenv("TMP", str(sys_tmp))
    monkeypatch.setenv("TMPDIR", str(sys_tmp))
    monkeypatch.setenv("LOCALAPPDATA", str(sys_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(sys_tmp))
    try:
        with pytest.raises(OSError, match="Reparse"):
            _mirror_project_base(proj, tmp_path / "dst_mir")
    finally:
        _remove_dir_junction(junc_cache)



@pytest.mark.fast
def test_w1_journal_v3_cleanup_removes_root_and_lane_staging_no_gitkeep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica cleanup_batch rimozione nk_2pc_journal_* e _cleanup_promoted_staging su lane senza .gitkeep."""
    from _internal.win32_2pc_engine.journal_multi import MultiBatchJournalV3
    from _internal.win32_2pc_engine.staging_guards import _cleanup_promoted_staging

    sim_tmp = tmp_path / "j_tmp"
    sim_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(tmp_path / "jv3_w1.key"))

    repo = tmp_path / "repo_w1_j"
    (repo / "scripts").mkdir(parents=True)
    tgt = repo / "scripts" / "a.py"
    tgt.write_text("x = 1\n", encoding="utf-8")
    _bid, jf, bd = MultiBatchJournalV3.begin_batch(repo, [("scripts/a.py", tgt)], lane_id="la", milestone="W1")
    j_root = jf.parent.parent
    MultiBatchJournalV3.cleanup_batch(jf, bd)
    assert (not jf.exists(), not bd.exists(), not j_root.exists()) == (True, True, True)

    lane_stg = repo / ".staging" / "lanes" / "la"
    (lane_stg / "scripts").mkdir(parents=True)
    promoted = lane_stg / "scripts" / "a.py"
    promoted.write_text("x = 2\n", encoding="utf-8")
    (lane_stg / ".gitkeep").write_text("", encoding="utf-8")
    _cleanup_promoted_staging(lane_stg, [promoted])
    assert (not (lane_stg / ".gitkeep").exists(), not lane_stg.exists()) == (True, True)


@pytest.mark.fast
def test_w1_commit_train_queue_ro_does_not_create_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014] Verifica commit_train_queue RO no-mkdir e mutex path-scoped su queue_path custom."""
    from _internal.win32_2pc_engine import commit_train_queue as ctq

    par_ro = tmp_path / "par_q_ro"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_ro))
    repo = tmp_path / "repo_q_ro"
    repo.mkdir()

    assert ctq.is_lane_turn(repo, "l1") == (True, None)
    assert ctq.dequeue_lane(repo, "l1") is False
    assert ctq.list_queue_items(repo) == []
    assert not par_ro.exists()

    custom_q = tmp_path / "custom" / "q.json"
    assert ctq._queue_mutex(repo, custom_q).mutex_name != ctq._queue_mutex(repo).mutex_name
    assert ctq.is_lane_turn(repo, "l1", queue_path=custom_q) == (True, None)
    assert not custom_q.parent.exists()


@pytest.mark.fast
def test_w2_diff_coverage_none_when_zero_branches(tmp_path: Path) -> None:
    """[C-018] Verifica diff_coverage=None quando num_branches==0 invece di 100.0 vacuo."""
    from _internal.nk_common.diff_coverage import compute_diff_branch_coverage

    cov_zero = tmp_path / "cov_zero.json"
    cov_zero.write_text(json.dumps({"files": {"scripts/a.py": {"summary": {"num_branches": 0, "covered_branches": 0}}}, "totals": {"num_branches": 0, "covered_branches": 0}}), encoding="utf-8")
    res_zero = compute_diff_branch_coverage(cov_zero, ["scripts/a.py"])
    assert (res_zero["found"], res_zero["diff_branch_coverage_pct"], res_zero["num_branches"]) == (True, None, 0)

    cov_ok = tmp_path / "cov_ok.json"
    cov_ok.write_text(json.dumps({"files": {"scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 3}}}}), encoding="utf-8")
    assert compute_diff_branch_coverage(cov_ok, ["scripts/a.py"])["diff_branch_coverage_pct"] == 75.0


@pytest.mark.fast
def test_w2_pareto_static_pass_blocked_on_python_and_global_floor(tmp_path: Path) -> None:
    """[C-018] Verifica blocco STATIC_PASS con Python diff/staged e pavimento global_branch_coverage."""
    g_flag, f_flag = tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", has_python_diff=True, k_mut=0.0, c_branch=0.0), workspace_root=tmp_path)
    assert (g_flag, "STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF" in f_flag, "k_mut>=0.80" in f_flag, "c_branch>=0.82" in f_flag) == (0, True, True, True)

    ws_lane = tmp_path / "ws_lane_only"
    (ws_lane / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "lanes" / "la" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane) == (1, ())

    (ws_lane / ".staging" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "scripts" / "root_m.py").write_text("X = 2\n", encoding="utf-8")
    assert "STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF" in tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)[1]

    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(global_branch_coverage=0.69), workspace_root=tmp_path) == (0, ("global_c_branch>=0.70",))
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(global_branch_coverage=0.70), workspace_root=tmp_path) == (1, ())
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(intent_track="DOC_TRACK", global_branch_coverage=0.50, k_mut=0.0, c_branch=0.0), workspace_root=tmp_path) == (1, ())


@pytest.mark.fast
def test_w2_oracle_bridge_fail_closed_scope_creep_and_dual_coverage() -> None:
    """[C-018] Verifica oracle_bridge: no doppio conteggio twin_mm, gt14/twin fail-closed e campi W2."""
    from _internal.tensor_rsi import oracle_bridge as tr_ora

    res_base = {
        "g_hard": 1, "q_v2": 91.0, "certification_tier": "CERTIFIED_PASS", "has_python_diff": True, "twin_mismatches_count": 2,
        "checks": {
            "benchmark_suite": {"tests_total": 10, "tests_passed": 10, "diff_branch_coverage_pct": 86.0, "true_branch_coverage_pct": 72.0},
            "mutation_gate": {"kill_rate": 0.9},
            "quality_diff_and_frontend": {"semantic_drift_findings": 1},
            "gt14_crit01_governance": {"other": 1},
            "twin_manifest_parity": {"passed": True, "mismatches": ["m1"]},
        },
    }
    snap_a = tr_ora.snapshot_from_oracle_result(res_base, "CODE_TRACK")
    assert (snap_a.scope_creep, snap_a.primary.semantic_drift_count, snap_a.gt14_governance_ok, snap_a.twin_parity_ok) == (1, 3, 0, 0)
    assert (snap_a.has_python_diff, snap_a.primary.c_branch, snap_a.global_branch_coverage) == (True, 0.86, 0.72)

    snap_strict = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "certification_tier": "CERTIFIED_PASS", "checks": {}}, "CODE_TRACK", strict_verify=True)
    snap_nonstrict = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "certification_tier": "CERTIFIED_PASS", "checks": {}}, "CODE_TRACK", strict_verify=False)
    assert (snap_strict.gt14_governance_ok, snap_strict.twin_parity_ok, snap_nonstrict.gt14_governance_ok, snap_nonstrict.twin_parity_ok) == (0, 0, 1, 1)

    snap_cov = tr_ora.snapshot_from_oracle_result({
        "g_hard": 1, "q_v2": 90.0, "certification_tier": "CERTIFIED_PASS",
        "checks": {
            "benchmark_suite": {"tests_total": 5, "tests_passed": 5, "diff_branch_coverage_pct": 85.0},
            "coverage_report": {"passed": True, "true_branch_coverage_pct": 75.0},
            "gt14_crit01_governance": {"skipped": True}, "twin_manifest_parity": {"passed": True, "mismatches": []},
        },
    }, "CODE_TRACK")
    assert (snap_cov.global_branch_coverage, snap_cov.gt14_governance_ok, snap_cov.twin_parity_ok) == (0.75, 1, 1)


@pytest.mark.fast
def test_w2_bandit_betavariate_clamp_and_acs_velocity_floor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-017] [C-018] Verifica clamp betavariate con p0=0 e floor ACS su last_velocity_delta."""
    from _internal.tensor_rsi import helper_ops as tr_hop

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bandit_w2.key"))
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 1.0} for _ in range(14)]
    dec = tr_cwb.select_operator_cold_warm(
        hist, ("SURGICAL_LOCAL_PATCH", "TEST_PORTFOLIO_OPTIMIZE"), prior_sig="sast_or_test_local",
        session_id="W2_BND", step_seq=1, iteration=1, ledger_tail_hash="0" * 64, workspace_root=tmp_path,
    )
    assert dec.regime == "WARM_BANDIT" and 0.0 <= dec.predicted_accept_prob <= 1.0

    acs = {"velocity_jump": 1000, "velocity_floor": 5000, "velocity_step_floor": 10}
    assert tr_hop.acs_spike_match(100, 0, 2, acs, {"last_velocity_delta": 2000}) is False
    assert tr_hop.acs_spike_match(5000, 0, 2, acs, {"last_velocity_delta": 2000}) is True
    assert tr_hop.acs_spike_match(100, 0, 10, acs, {"last_velocity_delta": 2000}) is True


@pytest.mark.fast
def test_w3_diff_coverage_zero_branch_py_and_non_py_totals(tmp_path: Path) -> None:
    """[C-018] Copre W3 diff_coverage: 0-branch Python diff -> None senza totals, non-py -> totals."""
    from _internal.nk_common.diff_coverage import compute_diff_branch_coverage

    cov_p = tmp_path / "cov_w3.json"
    cov_p.write_text(json.dumps({
        "files": {"scripts/zero.py": {"summary": {"num_branches": 0, "covered_branches": 0}}},
        "totals": {"num_branches": 20, "covered_branches": 18},
    }), encoding="utf-8")
    res_py0 = compute_diff_branch_coverage(cov_p, ["scripts/zero.py"])
    assert res_py0["found"] is True and res_py0["diff_branch_coverage_pct"] is None and res_py0["scope"] == "diff"

    res_md = compute_diff_branch_coverage(cov_p, ["nk_genome/README.md"])
    assert res_md["scope"] == "totals" and res_md["diff_branch_coverage_pct"] == 90.0


@pytest.mark.fast
def test_w3_pareto_has_active_staged_py_skips_reparse_and_lanes(tmp_path: Path) -> None:
    """[C-018] Copre W3 _has_active_staged_py ignorando reparse point e .staging/lanes/."""
    ws = tmp_path / "ws_stg_py"
    (ws / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "scripts" / "lane_only.py").write_text("X = 1\n", encoding="utf-8")
    outside = tmp_path / "outside_stg"
    outside.mkdir()
    (outside / "ext.py").write_text("X = 2\n", encoding="utf-8")
    junc = ws / ".staging" / "junc_scripts"
    _create_dir_junction(junc, outside)
    try:
        assert tr_par._has_active_staged_py(ws) is False
    finally:
        _remove_dir_junction(junc)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "real.py").write_text("X = 3\n", encoding="utf-8")
    assert tr_par._has_active_staged_py(ws) is True



@pytest.mark.fast
def test_c013_guards_ratchet_dual_schema_and_errors(tmp_path: Path) -> None:
    """[C-013] Copre guards_ratchet: _coerce_finite_pass_rate, _extract_dual_schema_baseline e ratchet."""
    from _internal.win32_2pc_engine import guards_ratchet as gr

    with pytest.raises(TwoPhaseCommitError):
        gr._coerce_finite_pass_rate(True)
    with pytest.raises(TwoPhaseCommitError):
        gr._coerce_finite_pass_rate(float("nan"))

    mets, pct, tot = gr._extract_dual_schema_baseline({"total_tests": 10, "pass_rate_pct": 100.0, "failed_tests": 0})
    assert (pct, tot, mets["unit_tests_total"], mets["failed_tests"]) == (100.0, 10, 10, 0)

    res_dict = gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}, None, lambda _p: [])
    assert res_dict["verdict"] == "PASS"

    dst_bl = tmp_path / "nk_tracking" / "quality_baseline.json"
    stg_bl = tmp_path / ".staging" / "nk_tracking" / "quality_baseline.json"
    dst_bl.parent.mkdir(parents=True)
    stg_bl.parent.mkdir(parents=True)
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 6}}}), encoding="utf-8")
    assert gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)["total_tests"] == 6


@pytest.mark.fast
def test_c013_guards_ratchet_staging_regression_and_entry_names(tmp_path: Path) -> None:
    """[C-013] Copre guards_ratchet su regressione pass_rate e _validate_entry_name ADS/Win32."""
    from _internal.win32_2pc_engine import guards_ratchet as gr

    dst_bl = tmp_path / "dst.json"
    stg_bl = tmp_path / "stg.json"
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 95.0}}}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="100.0%"):
        gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)
    with pytest.raises(TwoPhaseCommitError, match="ADS"):
        gr._validate_entry_name("a.txt:evil")
    with pytest.raises(TwoPhaseCommitError, match="Win32"):
        gr._validate_entry_name("bad_space ")


@pytest.mark.fast
def test_c013_guards_sandbox_holdout_dry_run_and_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-013] Copre guards_sandbox: holdout nested, dry-run block e _enforce_batch_baseline_ratchet."""
    from _internal.win32_2pc_engine import guards_sandbox as gs

    assert gs._has_nested_holdout_failure({"holdout_verification": {"passed": False}}) is True
    assert gs._has_nested_holdout_failure({"holdout_verification": "bad"}) is True
    assert gs._has_holdout_failure({"f_holdout": 1}) is True
    assert gs._has_holdout_failure({"f_holdout": 0}) is False

    for bad_rep in ({}, {"dry_run": True, "passed": True}, {"status": "FAIL", "passed": False}):
        with pytest.raises(TwoPhaseCommitError):
            gs.validate_sandbox_report_not_dry_run(bad_rep)
    gs.validate_sandbox_report_not_dry_run({"status": "PASS", "passed": True, "exit_code": 0})

    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "g.key")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces.json"))
    root = tmp_path / "repo_gs"
    (root / "nk_tracking").mkdir(parents=True)
    (root / ".staging" / "nk_tracking").mkdir(parents=True)
    (root / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "skills_audited": {"value": 11}}}), encoding="utf-8")
    stg_bl = root / ".staging" / "nk_tracking" / "quality_baseline.json"
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "skills_audited": {"value": 10}}}), encoding="utf-8")
    tok = gov_auth.mint_governance_token("OverrideRatchet", key_path=kp)
    ovr: list[str] = []
    gs._enforce_batch_baseline_ratchet(root, root / ".staging", [stg_bl], True, True, "OverrideRatchet", ovr, governance_token=tok)
    assert ovr == ["ratchet_down:nk_tracking/quality_baseline.json"]


@pytest.mark.fast
def test_c018_materializer_nvme_eval_and_staging_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre materializer: resolve_candidate_dir, _validate_rel_path, _eval_candidate_in_nvme e rollback."""
    from _internal.tensor_rsi import materializer as mat

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    cand_dir = mat.resolve_candidate_dir("SID_1", "CAND_1")
    (cand_dir / "scripts").mkdir(parents=True)
    (cand_dir / "scripts" / "x.py").write_text("X = 42\n", encoding="utf-8")
    assert mat._validate_rel_path("scripts\\x.py") == "scripts/x.py"
    with pytest.raises(ValueError):
        mat._validate_rel_path("../escape.py")

    ws = tmp_path / "ws_mat"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "base.py").write_text("B = 1\n", encoding="utf-8")
    seen_files: list[bool] = []
    res, _sha, info = mat.materialize_and_evaluate(
        ws, "SID_1", "CAND_1",
        lambda: seen_files.append((ws / ".staging" / "scripts" / "x.py").is_file()) or "OK",
        eval_in_nvme=True,
    )
    assert (res, len(seen_files), "materialized" in info) == ("OK", 1, True)
    assert not (ws / ".staging" / "scripts" / "x.py").exists()


@pytest.mark.fast
def test_c018_materializer_staging_mutex_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre materialize_and_evaluate in staging con rollback creato ex-novo."""
    from _internal.tensor_rsi import materializer as mat

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_rb"))
    cand_dir = mat.resolve_candidate_dir("SID_RB", "CAND_RB")
    (cand_dir / "scripts").mkdir(parents=True)
    (cand_dir / "scripts" / "new_cand.py").write_text("Y = 1\n", encoding="utf-8")
    ws = tmp_path / "ws_rb"
    (ws / ".staging").mkdir(parents=True)
    res, _sha, info = mat.materialize_and_evaluate(
        ws, "SID_RB", "CAND_RB",
        lambda: "OK_STG" if (ws / ".staging" / "scripts" / "new_cand.py").is_file() else "MISS",
        eval_in_nvme=False, snapshot_base_dir=tmp_path / "snaps",
    )
    assert (res, info["rolled_back"]) == ("OK_STG", True)
    assert not (ws / ".staging" / "scripts" / "new_cand.py").exists()


@pytest.mark.fast
def test_c017_helper_ops_pareto_bisect_and_cas(tmp_path: Path) -> None:
    """[C-017] Copre helper_ops: pareto_add_node, beta_quantile_bisect, check_state_cas e validate_session_record."""
    from _internal.tensor_rsi import helper_ops as ho

    entries = [{"state_hash": "h0", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0, "secondary": (0.8,), "niche": (0, 0), "fp_key": (1, 0), "obj_vec": (80.0, 0.8), "score": (80.0, 0.8)}]
    better = {"state_hash": "h1", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 90.0, "secondary": (0.9,)}
    res_add = ho.pareto_add_node(entries, better, 5, lambda fc, dc: (fc, dc), lambda s: tuple(s), lambda a, b: a[0] > b[0], lambda v, d: float(v) if v is not None else d)
    assert res_add is not None and len(res_add) == 1 and res_add[0]["state_hash"] == "h1"
    assert ho.pareto_add_node([], {"g_hard": 0}, 5, lambda a, b: (a, b), lambda s: (0.0,), lambda a, b: False, lambda v, d: d) is None
    assert ho.beta_quantile_bisect(lambda a, b, x: x, 0.0, 0.0, lambda v, d: float(v)) == 0.0
    assert 0.0 < ho.beta_quantile_bisect(lambda a, b, x: x, 5.0, 10.0, lambda v, d: float(v)) < 1.0
    assert ho.next_ledger_prev_hash(tmp_path / "miss.jsonl", lambda _p: {}, RuntimeError) == "0" * 64
    assert ho.select_cell_ops("Z0", "CODE_BUILD", "DOC_TRACK", 1, ("OP_DOC_ALIGN",)) == ("OP_DOC_ALIGN",)

    sp = tmp_path / "st.json"
    sp.write_text(json.dumps({"active_ticket_sha256": "abc", "closed": False}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="ACTIVE_SESSION_CONFLICT"):
        ho.check_state_cas(sp, 1, "s1", None, json.loads, RuntimeError)


@pytest.mark.fast
def test_c017_co_executor_fsm_e2e_and_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-017] Copre TensorRSICoExecutor intake->diagnose->propose->evaluate->decide->record, status e abort."""
    from _internal.tensor_rsi import co_executor as ce

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "co_trsi.key"))
    ws = tmp_path / "ws_co"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    exec_obj = ce.TensorRSICoExecutor(workspace_root=ws)
    assert exec_obj.execute_step("status").phase == "NONE"

    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80)
    cand_s = _mk_snap(q_v2=93.0, v_sec_hyg=0.88)
    s1 = exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    hyps = [
        {"hypothesis_id": "H1", "statement": "fix A", "target_ref": "scripts/m.py:1", "falsification_test": "pytest -k a"},
        {"hypothesis_id": "H2", "statement": "fix B", "target_ref": "scripts/m.py:2", "falsification_test": "pytest -k b"},
    ]
    s2 = exec_obj.execute_step("diagnose", ticket=s1.ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]})
    s3 = exec_obj.execute_step("propose", ticket=s2.ticket)
    s4 = exec_obj.execute_step("evaluate", ticket=s3.ticket, candidate_snapshot=cand_s)
    s5 = exec_obj.execute_step("decide", ticket=s4.ticket)
    s6 = exec_obj.execute_step("record", ticket=s5.ticket)
    assert (s5.status, s6.phase) == ("OK", "RECORDED")
    assert exec_obj.execute_step("status", ticket=s6.ticket).phase == "RECORDED"

    with pytest.raises(ce.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        exec_obj.execute_step("intake", input_data={"baseline_snapshot": {}})
    s_ab = exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    assert exec_obj.execute_step("abort", ticket=s_ab.ticket).phase == "ABORTED"



@pytest.mark.fast
def test_c013_sublane_consolidator_discover_merge_and_snapshot(tmp_path: Path) -> None:
    """[C-013] Copre sublane_consolidator: is_sublane_of, discover_sublanes, disjoint merge e snapshot restore."""
    from _internal.win32_2pc_engine import sublane_consolidator as sc

    assert sc.is_sublane_of("par_sub1", "par") is True
    assert sc.is_sublane_of("par", "par") is False
    repo = tmp_path / "repo_sub"
    (repo / ".staging" / "lanes" / "par_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par-b" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "par-b" / "scripts" / "b.py").write_text("B = 2\n", encoding="utf-8")
    found = sc.discover_sublanes(repo, "par")
    assert [s[0] for s in found] == ["par-b", "par_a"]

    merged, dels, conflicts = sc._detect_and_collect_disjoint_merge(repo, found)
    assert (len(merged), dels, conflicts) == (2, [], [])
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "b.py").write_text("X = 1\n", encoding="utf-8")
    _, _, conf2 = sc._detect_and_collect_disjoint_merge(repo, found)
    assert len(conf2) == 1

    tmp_m = tmp_path / "tmp_m"
    hashes = sc._materialize_tmp_with_hashes(repo, tmp_m, merged, ["scripts/old.py"])
    assert len(hashes) == 2 and (tmp_m / ".deleted_files.json").is_file()
    assert sc._run_structural_merge_check(tmp_m, "par")["passed"] is True

    parent_stg, snap_d = repo / ".staging" / "lanes" / "par", tmp_path / "snap_p"
    (parent_stg / "scripts").mkdir(parents=True)
    (parent_stg / "scripts" / "orig.py").write_text("ORIG = 1\n", encoding="utf-8")
    existed = sc._snapshot_parent_staging(parent_stg, snap_d)
    (parent_stg / "scripts" / "orig.py").write_text("CORRUPT\n", encoding="utf-8")
    sc._restore_parent_staging_snapshot(parent_stg, snap_d, existed)
    assert (parent_stg / "scripts" / "orig.py").read_text(encoding="utf-8") == "ORIG = 1\n"


@pytest.mark.fast
def test_c013_promoter_helpers_quarantine_and_deletions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-013] Copre quarantine_staging, collect_validated_deletions e _enforce_staged_payload_governance."""
    from _internal.win32_2pc_engine import promoter_helpers as ph

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "tmp_q"))
    repo = tmp_path / "repo_ph"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    q_res = ph.quarantine_staging(repo)
    assert q_res["quarantined_count"] == 1 and not (repo / ".staging" / "scripts" / "x.py").exists()

    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "dead.py").write_text("D = 1\n", encoding="utf-8")
    del_m = repo / ".staging" / ".deleted_files.json"
    del_m.write_text('["scripts/dead.py"]', encoding="utf-8")
    validated = ph.collect_validated_deletions(del_m, repo, repo.resolve(), False)
    assert validated[0][0] == "scripts/dead.py"

    del_m.write_text('["nk_tracking/oracle_lock.json"]', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="governance"):
        ph.collect_validated_deletions(del_m, repo, repo.resolve(), False)

    pn = repo / "PATCH_NOTES.md"
    pn.write_text("# Notes\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="PATCH_NOTES.md"):
        ph._enforce_staged_payload_governance(Path("PATCH_NOTES.md"), "PATCH_NOTES.md", "patch_notes.md", pn, b"# Notes\n## `[2.0.0]` New\n", False, None, None, repo_root=repo)


@pytest.mark.fast
def test_c014_delta_regate_seqlock_metrics_and_baseline(tmp_path: Path) -> None:
    """[C-014] Copre delta_regate: seqlock consistency, _extract_pytest_metrics e _eval_regate_baseline."""
    from _internal.win32_2pc_engine import delta_regate as dr

    assert dr._is_seqlock_pending({"seqlock_writing": True}) is True
    assert dr._is_seqlock_pending({"seqlock_seq": 3}) is True
    assert dr._is_seqlock_pending({"seqlock_seq": 4}) is False
    h = {"seq": 2, "seqlock_seq": 4, "last_record_hash": "a", "hmac_sha256": "b"}
    assert dr._heads_seqlock_consistent(h, dict(h)) is True
    assert dr._heads_seqlock_consistent(h, {**h, "seq": 3}) is False

    pm = dr._extract_pytest_metrics({"passed": 8, "failed": 1, "errors": 1, "skipped": 0, "xfailed": 0, "deselected": 2, "duration_s": 1.5})
    assert (pm["total"], pm["failed"], pm["deselected"]) == (10, 2, 2)
    assert dr._has_filter_flags(["-m", "fast"]) is True

    bl_p = tmp_path / "quality_baseline.json"
    bl_p.write_text(json.dumps({"metrics": {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}, "true_branch_coverage_pct": {"value": 70.0}}}), encoding="utf-8")
    ok_cov, _ = dr._eval_regate_baseline(bl_p, {"passed": 5, "failed": 0, "skipped": 0, "total": 5, "duration_s": 0.5, "coverage": None}, True, True, 0)
    assert ok_cov is True


@pytest.mark.fast
def test_c013_staging_guards_json_validation_and_bytecode_purge(tmp_path: Path) -> None:
    """[C-013] Copre validate_staging_json_files, _purge_production_bytecode e record_session_anchor_commit."""
    from _internal.win32_2pc_engine import staging_guards as sg

    repo = tmp_path / "repo_sg"
    (repo / ".staging" / "lanes" / "lx").mkdir(parents=True)
    (repo / ".staging" / "ok.json").write_bytes(b"\xef\xbb\xbf" + b'{"a":1}')
    (repo / ".staging" / "lanes" / "lx" / "ignored_bad.json").write_text("{bad", encoding="utf-8")
    ok, errs = sg.validate_staging_json_files(repo / ".staging")
    assert (ok, errs) == (True, [])

    (repo / ".staging" / "bad.json").write_text('{"u":"\ufffd"}', encoding="utf-8")
    ok2, errs2 = sg.validate_staging_json_files(repo / ".staging")
    assert ok2 is False and len(errs2) >= 1

    pc = repo / "scripts" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "m.cpython-312.pyc").write_bytes(b"0")
    sg._purge_production_bytecode(repo, ["scripts/m.py"])
    assert not pc.exists()

    sg.record_session_anchor_commit(repo, "M-SG", [{"relative_path": "scripts/m.py"}], deleted_files=[])
    assert (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").is_file()



@pytest.mark.fast
def test_c018_cold_warm_bandit_novelty_pareto_archive_and_voi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre NoveltyGate, ParetoArchive niche eviction, wilson_lcb, compute_voi_stop e CALIBRATED_VOI."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bandit_c18.key"))
    ng = tr_cwb.NoveltyGate()
    assert ng.is_novel({"a.py": "def f():\n  return 1\n"})[0] is True
    assert ng.is_novel({"a.py": "def f():  # comment\n    return 1\n"})[0] is False

    arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=tmp_path)
    assert arc.add_feasible({"state_hash": "s1", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0, "secondary": [0.8]}) is True
    assert arc.add_feasible({"state_hash": "s2", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 81.0, "secondary": [0.7]}) is True
    assert arc.add_feasible({"state_hash": "s3", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 82.0, "secondary": [0.6]}) is True
    assert len(arc.entries) == 2

    assert tr_cwb.wilson_lcb_95(0, 0) == 0.0 and tr_cwb.wilson_lcb_95(9, 10) > 0.5
    assert tr_cwb.jeffreys_lcb_90_stochastic(9, 10) > 0.6
    assert tr_cwb.compute_voi_stop(n_samples=35, g_hard=1, iteration=2, q_star=95.0, expected_improvement_k=0.5, elapsed_s=80.0)[1] is True

    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 0.9, "predicted_accept_prob": 0.1} for _ in range(32)]
    dec = tr_cwb.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_ORACLE_HARDENING"), prior_sig="sast_or_test_local", session_id="S_CAL", step_seq=2, iteration=2, ledger_tail_hash="0" * 64, q_star=98.0, expected_improvement_k=0.1, elapsed_s=100.0, workspace_root=tmp_path)
    assert dec.regime == "CALIBRATED_VOI" and dec.calibration_degraded is True and dec.voi_should_stop is True


@pytest.mark.fast
def test_c011_win32_mutex_posix_fallback_and_affinity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-011] Copre Win32NamedMutex branch POSIX simulated, re-entry e timeout."""
    from _internal.win32_2pc_engine import constants as w2_const

    monkeypatch.setattr(w2_const, "_get_active_kernel32", lambda: None)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    class _FakeFcntl:
        LOCK_EX = 2
        LOCK_NB = 4
        LOCK_UN = 8
        def flock(self, _fd: int, _op: int) -> None:
            return None

    monkeypatch.setattr(w2_const, "_fcntl", _FakeFcntl())
    m1 = w2_mtx.Win32NamedMutex("Global\\NK_Posix_G1", timeout_ms=200, is_path=False)
    m2 = w2_mtx.Win32NamedMutex("Global\\NK_Posix_G1", timeout_ms=200, is_path=False)
    with m1:
        with m2:
            assert m1.acquired is True and m2.acquired is True
    assert m1.acquired is False and m2.acquired is False


@pytest.mark.fast
def test_c017_step_handlers_z3_halt_novelty_reject_and_conservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-017] Copre handle_propose Z3 halt, NoveltyGate duplicate reject e conservation fail in handle_decide."""
    from _internal.tensor_rsi import co_executor as ce, step_handlers as sh

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "sh_trsi.key"))
    ws = tmp_path / "ws_sh"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")

    ex = ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=20)
    z3_out = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 490_000}, baseline_snapshot=base_s)
    assert z3_out.status == "HALT"

    s1 = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    hyps_sh = [
        {"hypothesis_id": "H1", "statement": "fix 1", "target_ref": "scripts/a.py:1", "falsification_test": "pytest -k 1"},
        {"hypothesis_id": "H2", "statement": "fix 2", "target_ref": "scripts/a.py:2", "falsification_test": "pytest -k 2"},
    ]
    s2 = ex.execute_step("diagnose", ticket=s1.ticket, input_data={"hypotheses": hyps_sh, "scope_files": ["scripts/a.py"]})
    s3 = ex.execute_step("propose", ticket=s2.ticket)
    s4 = ex.execute_step("evaluate", ticket=s3.ticket, input_data={"files_map": {"a.py": "x=1"}}, candidate_snapshot=_mk_snap(q_v2=93.0, tests_total=10))
    with pytest.raises(ce.TicketAuthError, match="TICKET_REPLAY_DETECTED|NoveltyGate"):
        ex.execute_step("evaluate", ticket=s3.ticket, input_data={"files_map": {"a.py": "x=1"}}, candidate_snapshot=_mk_snap(q_v2=93.0, tests_total=10))
    s5 = ex.execute_step("decide", ticket=s4.ticket)
    assert s5.pareto_decision is not None and s5.pareto_decision.accepted is False
    assert sh._resolve_lane_id(" ") is None


@pytest.mark.fast
def test_c017_co_executor_cli_status_and_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-017] Copre run_tensor_cli status --json e gestione errori TicketAuthError."""
    from _internal.tensor_rsi import co_executor as ce

    rc_ok = ce.run_tensor_cli(["--step", "status", "--root", str(tmp_path), "--json"])
    out_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0 and out_ok["phase"] == "NONE"

    rc_err = ce.run_tensor_cli(["--step", "diagnose", "--root", str(tmp_path), "--ticket", "bad_tkt", "--json"])
    out_err = json.loads(capsys.readouterr().out)
    assert rc_err == 2 and out_err["status"] == "ERROR"


@pytest.mark.fast
def test_c013_staged_payload_governance_block_and_lock_refreeze_errors(
    tmp_path: Path
) -> None:
    """[C-013] [C-016] Copre _enforce_staged_payload_governance su checkpoint e verify_impacted_locks_pre_swap su lock manomesso."""
    from _internal.win32_2pc_engine import promoter_helpers as ph

    repo = tmp_path / "repo_gov_err"
    (repo / "nk_tracking").mkdir(parents=True)
    cp = repo / "nk_tracking" / "checkpoint_1.json"
    cp.write_text("{}", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="governance"):
        ph._enforce_staged_payload_governance(Path("nk_tracking/checkpoint_1.json"), "nk_tracking/checkpoint_1.json", "nk_tracking/checkpoint_1.json", cp, b"{}", False, None, None, repo_root=repo)

    (repo / "tests").mkdir(parents=True)
    tu = repo / "tests" / "test_a.py"
    tu.write_text("def test_a():\n    assert True\n", encoding="utf-8")
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_a.py": compute_lf_sha256(tu)})
    tu.write_text("def test_a():\n    assert False\n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_INVALID"):
        w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/test_a.py"])


@pytest.mark.fast
def test_c011_engine_shadow_swap_abort_and_ipc_pointer(tmp_path: Path) -> None:
    """[C-011] Copre _shadow_swap_fallback, abort e create_ipc_pointer in TwoPhaseCommitEngine."""
    eng = w2_eng.TwoPhaseCommitEngine()
    src, dst = tmp_path / "src.bin", tmp_path / "dst.bin"
    src.write_bytes(b"v1")
    assert eng._shadow_swap_fallback(src, dst) is True
    assert dst.read_bytes() == b"v1"
    src.write_bytes(b"v2")
    assert eng._shadow_swap_fallback(src, dst) is True
    assert dst.read_bytes() == b"v2"

    prep = eng.prepare(tmp_path / "ab_tgt.txt", "abort_me")
    ab = eng.abort(prep, reason="manual_abort")
    assert ab.verdict == "ABORT" and ab.reason == "manual_abort"
    ptr = eng.create_ipc_pointer(tmp_path / "ipc.json", '{"k": 1}', mime_type="application/json")
    assert ptr.status == "OK" and ptr.byte_size == 8


@pytest.mark.fast
def test_c011_engine_commit_failure_and_sha_mismatch_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-011] Copre rollback su _execute_atomic_commit False e su SHA mismatch su disco."""
    eng = w2_eng.TwoPhaseCommitEngine()
    tgt = tmp_path / "keep.txt"
    tgt.write_text("ORIG", encoding="utf-8")
    prep = eng.prepare(tgt, "NEW_DATA")
    monkeypatch.setattr(eng, "_execute_atomic_commit", lambda _s, _d: False)
    v_fail = eng.commit(prep)
    assert v_fail.verdict == "ABORT" and tgt.read_text(encoding="utf-8") == "ORIG"

    prep2 = eng.prepare(tgt, "NEW_DATA_2")
    prep2 = prep2.model_copy(update={"expected_sha256": "0" * 64})
    monkeypatch.setattr(eng, "_execute_atomic_commit", lambda s, d: os.replace(s, d) is None)
    v_sha = eng.commit(prep2)
    assert v_sha.verdict == "ABORT" and tgt.read_text(encoding="utf-8") == "ORIG"


@pytest.mark.fast
def test_c011_win32_atomic_replace_error_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-011] Copre win32_atomic_replace fail e ramo fallback os.replace su errore MoveFileExW."""
    monkeypatch.setattr(w2_eng.TwoPhaseCommitEngine, "_execute_atomic_commit", lambda _self, _s, _d: False)
    with pytest.raises(TwoPhaseCommitError, match="sostituire atomicamente"):
        w2_eng.win32_atomic_replace(tmp_path / "a.txt", tmp_path / "b.txt", max_retries=1)

    monkeypatch.undo()
    eng = w2_eng.TwoPhaseCommitEngine()
    eng.MAX_RETRIES = 1
    monkeypatch.setattr(w2_eng._consts, "_get_active_kernel32", lambda: None)
    src, dst = tmp_path / "r_src.txt", tmp_path / "r_dst.txt"
    src.write_text("ok", encoding="utf-8")
    assert eng._execute_atomic_commit(src, dst) is True
    assert dst.read_text(encoding="utf-8") == "ok"


@pytest.mark.fast
def test_c012_tensor_session_guard_quarantine_close_and_payloads(tmp_path: Path) -> None:
    """[C-012] Copre close_active_tensor_session_post_commit, quarantine block e verify_staged_payloads_tensor_session."""
    root = tmp_path / "ws_tsg"
    (root / "nk_tracking" / "tensor_sessions").mkdir(parents=True)
    assert w2_tsg.close_active_tensor_session_post_commit(root) is False
    slot = w2_tsg.resolve_slot_path_for_2pc(root)
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text("{}", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="Quarantena staging bloccata"):
        w2_tsg.assert_no_active_tensor_session_for_quarantine(root)
    assert w2_tsg.close_active_tensor_session_post_commit(root) is True
    assert w2_tsg.verify_staged_payloads_tensor_session(root, {"a.py": b"x"}) is False


@pytest.mark.fast
def test_c012_tensor_session_guard_prune_and_git_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-012] Copre _is_safe_prunable_dir, _prune_deleted_parent_dirs, build_namespaced_stash_ref e run_git_sync."""
    root = tmp_path / "ws_prune"
    sub = root / "pkg" / "deep"
    sub.mkdir(parents=True)
    prot = root / "scripts"
    prot.mkdir(parents=True)
    assert w2_tsg._is_safe_prunable_dir(prot, root, root.resolve()) is False
    assert w2_tsg._is_safe_prunable_dir(sub, root, root.resolve()) is True
    w2_tsg._prune_deleted_parent_dirs([sub], root, root.resolve())
    assert not sub.exists() and not (root / "pkg").exists()
    assert w2_tsg.build_namespaced_stash_ref("lane_a").startswith("nk_2pc_lane_a_")
    import shutil
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    assert w2_tsg.run_git_sync(root, [], []) is False


@pytest.mark.fast
def test_c012_staging_guards_json_validation_cleanup_and_purge(tmp_path: Path) -> None:
    """[C-012] Copre validate_staging_json_files, _cleanup_promoted_staging e _purge_production_bytecode."""
    stg = tmp_path / ".staging"
    (stg / "lanes" / "l1").mkdir(parents=True)
    (stg / "lanes" / "l1" / "skip.json").write_text("{bad", encoding="utf-8")
    (stg / "ok.json").write_text('{"a": 1}', encoding="utf-8")
    ok_j, errs_j = w2_sg.validate_staging_json_files(stg)
    assert ok_j is True and errs_j == []

    (stg / "bad.json").write_text("{bad", encoding="utf-8")
    (stg / "fffd.json").write_text('{"a": "\ufffd"}', encoding="utf-8")
    (stg / "raw.json").write_bytes(b"\xff\xfe")
    ok_bad, errs_bad = w2_sg.validate_staging_json_files(stg)
    assert ok_bad is False and len(errs_bad) >= 3

    (stg / "empty_sub").mkdir()
    w2_sg._cleanup_promoted_staging(stg, [stg / "ok.json", stg / "bad.json", stg / "fffd.json", stg / "raw.json"])
    assert (stg / ".gitkeep").is_file()
    pc = tmp_path / "scripts" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "a.pyc").write_bytes(b"0")
    w2_sg._purge_production_bytecode(tmp_path, touched_rel_paths=["scripts/a.py", "README.md"])
    assert not pc.exists()


@pytest.mark.fast
def test_c013_journal_rollback_existing_new_and_errors(tmp_path: Path) -> None:
    """[C-013] Copre BatchJournalV2.begin_batch e rollback_from_manifest (esistente, nuovo, preimage mancante/corrotta)."""
    root = tmp_path / "ws_jrn"
    root.mkdir()
    f_ex = root / "ex.txt"
    f_ex.write_text("PRE", encoding="utf-8")
    f_new = root / "new.txt"
    _bid, j_root, b_dir = w2_jrn.BatchJournalV2.begin_batch(root, [("ex.txt", f_ex), ("ex.txt", f_ex), ("new.txt", f_new)])
    f_ex.write_text("MOD", encoding="utf-8")
    f_new.write_text("CREATED", encoding="utf-8")
    manifest = json.loads((j_root / "active_batch.json").read_text(encoding="utf-8"))
    restored = w2_jrn.BatchJournalV2.rollback_from_manifest(manifest, b_dir)
    assert len(restored) == 2 and f_ex.read_text(encoding="utf-8") == "PRE" and not f_new.exists()

    bad_m = {"entries": [{"target_path": str(f_ex), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")}]}
    with pytest.raises(TwoPhaseCommitError, match="Pre-immagine journal mancante"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(bad_m)
    w2_jrn.BatchJournalV2.cleanup_journal(j_root, b_dir)


@pytest.mark.fast
def test_c013_journal_recover_crashed_batches_and_orphan_prune(tmp_path: Path) -> None:
    """[C-013] Copre recover_crashed_batches (valido e corrotto) e _prune_orphan_v2_batch_dirs."""
    root = tmp_path / "ws_jrec"
    root.mkdir()
    tgt = root / "data.txt"
    tgt.write_text("SAFE", encoding="utf-8")
    _bid, j_root, _b_dir = w2_jrn.BatchJournalV2.begin_batch(root, [("data.txt", tgt)])
    tgt.write_text("DIRTY", encoding="utf-8")
    (j_root / "orphan_dir").mkdir(parents=True)
    rec, norms = w2_jrn.BatchJournalV2.recover_crashed_batches(root)
    assert len(rec) == 1 and rec[0]["action"] == "ROLLED_BACK_BATCH"
    assert tgt.read_text(encoding="utf-8") == "SAFE" and len(norms) == 1

    (j_root / "active_batch.json").parent.mkdir(parents=True, exist_ok=True)
    (j_root / "active_batch.json").write_text("{corrupt", encoding="utf-8")
    rec_err, _ = w2_jrn.BatchJournalV2.recover_crashed_batches(root)
    assert rec_err[0]["action"] == "ERROR"
    w2_jrn.BatchJournalV2.cleanup_journal(j_root)


@pytest.mark.fast
def test_c013_staging_guards_anchor_and_override_audit(tmp_path: Path) -> None:
    """[C-013] Copre record_session_anchor_commit e record_governance_override_audit su session_anchor.jsonl."""
    root = tmp_path / "ws_anc"
    w2_sg.record_session_anchor_commit(root, "MS-1", [{"relative_path": "scripts/a.py"}], ["scripts/old.py"])
    audit = w2_sg.record_governance_override_audit(root, "MS-1", "emergency hotfix", ["scripts/a.py"])
    anchor = root / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    lines = anchor.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and len(audit["audit_sha256"]) == 64


@pytest.mark.fast
def test_c013_engine_commit_missing_staging_and_ipc_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-013] Copre commit su staging mancante/corrotto e create_ipc_pointer con abort."""
    eng = w2_eng.TwoPhaseCommitEngine()
    prep = eng.prepare(tmp_path / "t.txt", "abc")
    Path(prep.staging_path).unlink()
    v_miss = eng.commit(prep)
    assert v_miss.verdict == "ABORT" and "does not exist" in (v_miss.reason or "")
    monkeypatch.setattr(eng, "atomic_write", lambda *_a, **_k: w2_eng._consts.TwoPhaseCommitVerdict(transaction_id="tx", verdict="ABORT", reason="fail"))
    with pytest.raises(TwoPhaseCommitError, match="Failed to commit IPC"):
        eng.create_ipc_pointer(tmp_path / "p.txt", "x")


@pytest.mark.fast
def test_g1_w4_direct_preimage_and_lane_base_seq(tmp_path: Path) -> None:
    """[C-013] [C-014] Copre collect_preimage_entries e _lookup_lane_base_seq post-W4."""
    from _internal.nk_common.lane_registry import register_lane, release_lane

    fa = tmp_path / "ex_w4.txt"
    fa.write_text("PRE_W4", encoding="utf-8")
    fb_p = tmp_path / "new_w4.txt"
    pre_dir = tmp_path / "preimages"
    pre_dir.mkdir()
    entries = w2_jrn.BatchJournalV2.collect_preimage_entries(
        [("ex_w4.txt", fa), ("ex_w4.txt", fa), ("new_w4.txt", fb_p)], pre_dir
    )
    assert len(entries) == 2
    assert (entries[0]["existed_before"], entries[1]["existed_before"]) == (True, False)
    assert entries[0]["preimage_sha256"] == hashlib.sha256(b"PRE_W4").hexdigest()
    assert Path(entries[0]["preimage_file"]).is_file()

    repo = tmp_path / "repo_w4_seq"
    (repo / ".staging").mkdir(parents=True)
    register_lane(repo, "w4_g1_lane", "cid_w4_g1", base_repo_seq=7)
    try:
        assert w2_cto._lookup_lane_base_seq(repo, "w4_g1_lane") == 7
        assert w2_cto._lookup_lane_base_seq(repo, "w4_g1_missing") is None
    finally:
        release_lane(repo, "w4_g1_lane", None, force=True)
