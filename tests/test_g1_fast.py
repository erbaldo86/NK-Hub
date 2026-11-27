# -*- coding: utf-8 -*-
"""
Suite fast Grid G1 Zero-Mock per Win32 2PC Engine, Governance Auth, Lock Refreeze & Tensor-RSI.
Modulo: tests/test_g1_fast.py (C-011, C-012, C-013, C-014, C-016, C-017, C-018).
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.tensor_rsi import (
    cold_warm_bandit as tr_cwb,
    pareto_gate as tr_par,
    policy_tensor as tr_pol,
    schemas as tr_sch,
    ticket_auth as tr_auth,
)
from _internal.win32_2pc_engine import (
    engine as w2_eng,
    governance_auth as gov_auth,
    lock_refreeze as w2_lr,
    mutex as w2_mtx,
    nonce_store as w2_ns,
    promoter as w2_prom,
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
    c1 = tr_pol.build_policy_cell(ws, "OPTIMIZATION", model_tier="pro", tokens_override=165_000, steps_override=10)
    c2 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="flash", tokens_override=190_000, steps_override=10)
    c3 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="carbon", tokens_override=210_000, steps_override=10)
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

