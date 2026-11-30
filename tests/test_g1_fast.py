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
import types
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


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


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
def test_g1_c011_engine_prepare_commit_shadow_abort_and_ipc(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-011] Verifica prepare, commit, abort SHA/CRC/manual, shadow_swap_fallback, replace e create_ipc_pointer 2PC."""
    _ = isolated_nk_env
    wal = w2_wal.WriteAheadLogManager(wal_dir=tmp_path / ".wal")
    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=wal)
    tgt = tmp_path / "out.json"
    verdict = eng.atomic_write(tgt, '{"ok": true}')
    assert (verdict.verdict, tgt.read_text(encoding="utf-8")) == ("COMMIT", '{"ok": true}')

    ptr_b = eng.create_ipc_pointer(tmp_path / "ipc.bin", b"ipc-data", mime_type="application/octet-stream")
    ptr_s = eng.create_ipc_pointer(tmp_path / "ipc.json", '{"k": 1}', mime_type="application/json")
    assert (ptr_b.status, ptr_b.byte_size, ptr_s.status, ptr_s.byte_size) == ("OK", 8, "OK", 8)

    prep_sha = eng.prepare(tmp_path / "tamper.txt", "ORIG")
    Path(prep_sha.staging_path).write_text("TAMPER", encoding="utf-8")
    prep_crc = eng.prepare(tmp_path / "crc.txt", b"payload")
    assert [eng.commit(prep_sha).verdict, eng.commit(prep_crc.model_copy(update={"crc32": prep_crc.crc32 ^ 1})).verdict] == ["ABORT", "ABORT"]

    s_bin, d_bin = tmp_path / "src.bin", tmp_path / "dst.bin"
    s_bin.write_bytes(b"v1")
    assert (eng._shadow_swap_fallback(s_bin, d_bin), d_bin.read_bytes()) == (True, b"v1")
    s_bin.write_bytes(b"v2")
    assert (eng._shadow_swap_fallback(s_bin, d_bin), d_bin.read_bytes()) == (True, b"v2")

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
    from _internal.nk_common import nvme_storage_guards as nsg

    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "env.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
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

    tok_ok = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now - 8, nonce="0123abcd", token_version="v1")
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
def test_d3a_commit_train_queue_parallel_dir_and_ro_no_mkdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014] Verifica commit_train_queue: NK_PARALLEL_DIR, RO no-mkdir e mutex path-scoped."""
    from _internal.win32_2pc_engine import commit_train_queue as ctq

    repo = tmp_path / "repo_d3a"
    repo.mkdir(parents=True)
    ro_par = tmp_path / "ro_par_d3a"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(ro_par))
    assert ctq.is_lane_turn(repo, "l1") == (True, None)
    assert ctq.dequeue_lane(repo, "l1") is False
    assert ctq.list_queue_items(repo) == []
    assert not ro_par.exists()

    custom_par = tmp_path / "custom_par_d3a"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(custom_par))
    qp = ctq.resolve_commit_train_queue_path(repo)
    assert (qp.parent.parent, qp.name) == (custom_par.resolve(), "commit_train_queue.json")

    custom_q = tmp_path / "custom" / "q.json"
    assert ctq._queue_mutex(repo, custom_q).mutex_name != ctq._queue_mutex(repo).mutex_name
    assert ctq.is_lane_turn(repo, "l1", queue_path=custom_q) == (True, None)
    assert not custom_q.parent.exists()

    monkeypatch.setenv("NK_PARALLEL_DIR", "")
    with pytest.raises(ValueError, match="NK_PARALLEL_DIR"):
        ctq.resolve_commit_train_queue_path(repo)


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
def test_d6b_cleanup_batch_locked_root_and_lane_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica cleanup_batch locked/rimozione nk_2pc_journal_* e _cleanup_promoted_staging senza .gitkeep."""
    from _internal.win32_2pc_engine.journal_multi import MultiBatchJournalV3
    from _internal.win32_2pc_engine.staging_guards import _cleanup_promoted_staging

    sim_tmp = tmp_path / "j_tmp"
    sim_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(tmp_path / "jv3_hmac.key"))

    repo = tmp_path / "repo_d6b"
    (repo / "scripts").mkdir(parents=True)
    tgt = repo / "scripts" / "tgt.py"
    tgt.write_text("orig = 1\n", encoding="utf-8")

    _bid, jf, bd = MultiBatchJournalV3.begin_batch(repo, [("scripts/tgt.py", tgt)], lane_id="lc", milestone="M4")
    j_root = jf.parent.parent
    pre_files = list((bd / "preimages").glob("*.bin"))
    assert (jf.is_file(), len(pre_files)) == (True, 1)

    if sys.platform == "win32":
        with open(jf, "rb"):
            MultiBatchJournalV3.cleanup_batch(jf, bd)
        assert (jf.exists(), pre_files[0].exists()) == (True, True)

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
def test_pareto_gate_delegation_epsilon_and_active_staged_py(tmp_path: Path) -> None:
    """[C-018] Verifica delega _t1_pair_deltas, soglia epsilon/v_ste100 e _has_active_staged_py."""
    from _internal.tensor_rsi import helper_ops

    src = Path(tr_par.__file__).read_text(encoding="utf-8")
    assert ("def _t1_pair_deltas" not in src, tr_par._t1_pair_deltas is helper_ops.evaluate_tier1_pairs) == (True, True)

    base = _mk_snap(q_v2=95.0, v_sec_hyg=0.90, v_qual=0.80, v_eff=0.90, v_ste100=0.90)
    reg = base.model_copy(update={"primary": tr_sch.PrimaryInvariantVector(p_pass=0.9, k_mut=0.85, c_branch=0.85)})
    res_reg = tr_par.evaluate_pareto_decision(base, reg, "IMPROVEMENT", workspace_root=tmp_path)
    assert (res_reg.verdict, res_reg.accepted) == ("REJECT_TIER1_REGRESSION", False)

    at_edge = base.model_copy(update={"secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.885, v_qual=0.90, v_eff=0.90, v_ste100=0.90)})
    res_edge = tr_par.evaluate_pareto_decision(base, at_edge, "IMPROVEMENT", workspace_root=tmp_path)
    assert (res_edge.accepted, res_edge.band_violations) == (True, ())

    drop_ste = base.model_copy(update={"secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.95, v_eff=0.95, v_ste100=0.87)})
    res_ste = tr_par.evaluate_pareto_decision(base, drop_ste, "IMPROVEMENT", workspace_root=tmp_path)
    assert (res_ste.accepted, any(v.startswith("v_ste100:") for v in res_ste.band_violations)) == (False, True)

    ws = tmp_path / "ws_stg_py"
    (ws / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "scripts" / "lane_only.py").write_text("X = 1\n", encoding="utf-8")
    outside = tmp_path / "outside_stg"
    outside.mkdir()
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
def test_m3_mutation_guard_queue_barrier_replay_and_changelog(tmp_path: Path) -> None:
    """[C-013][C-014] Copre enqueue_lane, barrier, changelog fragments, _is_idempotent_baseline_replay e queue guard."""
    from _internal.win32_2pc_engine.commit_train_queue import (
        enqueue_lane,
        record_rebase_and_promote_barrier,
        resolve_commit_train_queue_path,
    )
    from _internal.win32_2pc_engine.post_commit_consolidator import (
        _is_idempotent_baseline_replay,
        materialize_changelog_fragments,
    )

    repo = tmp_path / "repo_m3"
    (repo / "nk_genome" / "changelog.d").mkdir(parents=True)
    qp = tmp_path / "q_mut.json"
    rec_a = enqueue_lane(repo, "l_sha", staging_manifest_sha256="a" * 64, queue_path=qp)
    rb = record_rebase_and_promote_barrier(repo, "l_rb_new", barrier_threshold=2, queue_path=qp)
    assert (rec_a["staging_manifest_sha256"], isinstance(rb, dict), rb["lane_id"], rb["rebase_count"]) == ("a" * 64, True, "l_rb_new", 1)

    pn, cd = repo / "nk_genome" / "PATCH_NOTES.md", repo / "nk_genome" / "changelog.d"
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

    missing, bl = tmp_path / "missing.json", tmp_path / "bl.json"
    bl.write_text(json.dumps({"history": []}), encoding="utf-8")
    r_empty = _is_idempotent_baseline_replay(bl, "b1")
    bl.write_text(json.dumps({"history": "bad"}), encoding="utf-8")
    r_bad = _is_idempotent_baseline_replay(bl, "b1")
    bl.write_text(json.dumps({"history": [{"reason": "M [batch:b1]"}]}), encoding="utf-8")
    assert (_is_idempotent_baseline_replay(missing, ""), _is_idempotent_baseline_replay(missing, "b1"), r_empty, r_bad, _is_idempotent_baseline_replay(bl, "b1")) == (False, False, False, False, True)

    outside, junc_q = tmp_path / "out_q", tmp_path / "junc_q"
    outside.mkdir()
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
        ".agents/plugins/nk-gate/hooks.json",
        ".agents/plugins/nk-gate/rules/AGENTS.md",
        ".agents/plugins.json",
        ".agents/AGENTS.md",
        "scripts/dast_sandbox_runner.py",
        "scripts/nk_acs_fastguard.py",
        "scripts/test_grid_selector.py",
        "scripts/test_grid_gardener.py",
        "scripts/vibe_sprint_router.py",
        "scripts/nk_session_bootstrap.py",
        "scripts/oracle_evaluator_l3.py",
        "scripts/builder_mutation_gate.py",
        "scripts/_internal/dast_sandbox_runner/runner.py",
        "scripts/_internal/quality_baseline_manager/ratchet.py",
        "scripts/_internal/nk_transcript_tools/cli.py",
        "scripts/_internal/nk_acs_fastguard/guard.py",
        "scripts/_internal/vibe_sprint_router/router_core.py",
        "scripts/_internal/nk_session_bootstrap/bootstrap.py",
        "scripts/_internal/oracle_evaluator_l3/evaluator_core.py",
        "scripts/_internal/builder_mutation_gate/audit_mode.py",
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
def test_w2_diff_coverage_and_pareto_static_pass(tmp_path: Path) -> None:
    """[C-018] Verifica diff_coverage=None/totals e blocco STATIC_PASS con Python diff e global_branch_coverage."""
    from _internal.nk_common.diff_coverage import compute_diff_branch_coverage

    cov_p = tmp_path / "cov_w3.json"
    cov_p.write_text(json.dumps({
        "files": {"scripts/zero.py": {"summary": {"num_branches": 0, "covered_branches": 0}}, "scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 3}}},
        "totals": {"num_branches": 20, "covered_branches": 18},
    }), encoding="utf-8")
    res_py0 = compute_diff_branch_coverage(cov_p, ["scripts/zero.py"])
    res_md = compute_diff_branch_coverage(cov_p, ["nk_genome/README.md"])
    cov_chk = (res_py0["found"], res_py0["diff_branch_coverage_pct"], res_py0["num_branches"], res_py0["scope"], compute_diff_branch_coverage(cov_p, ["scripts/a.py"])["diff_branch_coverage_pct"], res_md["scope"], res_md["diff_branch_coverage_pct"])
    assert cov_chk == (True, None, 0, "diff", 75.0, "totals", 90.0)

    g_flag, f_flag = tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", has_python_diff=True, k_mut=0.0, c_branch=0.0), workspace_root=tmp_path)
    assert (g_flag, "STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF" in f_flag, "k_mut>=0.80" in f_flag, "c_branch>=0.82" in f_flag) == (0, True, True, True)
    ws_lane = tmp_path / "ws_lane_only"
    (ws_lane / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "lanes" / "la" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane) == (1, ())
    (ws_lane / ".staging" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "scripts" / "root_m.py").write_text("X = 2\n", encoding="utf-8")
    assert "STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF" in tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)[1]
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(global_branch_coverage=0.81), workspace_root=tmp_path) == (0, ("global_c_branch>=0.82",))
    assert tr_par.evaluate_tier0_hard_gates(_mk_snap(global_branch_coverage=0.82), workspace_root=tmp_path) == (1, ())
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
    assert (snap_a.scope_creep, snap_a.primary.semantic_drift_count, snap_a.gt14_governance_ok, snap_a.twin_parity_ok) == (1, 2, 0, 0)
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
def test_w2_bandit_betavariate_clamp_priors_and_acs_floor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-017][C-018] Verifica clamp betavariate, select_prior_signature e floor ACS su last_velocity_delta."""
    from _internal.tensor_rsi import helper_ops as tr_hop

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bandit_w2.key"))
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 1.0} for _ in range(14)]
    dec = tr_cwb.select_operator_cold_warm(
        hist, ("SURGICAL_LOCAL_PATCH", "TEST_PORTFOLIO_OPTIMIZE"), prior_sig="sast_or_test_local",
        session_id="W2_BND", step_seq=1, iteration=1, ledger_tail_hash="0" * 64, workspace_root=tmp_path,
    )
    assert (dec.regime, 0.0 <= dec.predicted_accept_prob <= 1.0) == ("WARM_BANDIT", True)
    assert (
        tr_cwb.select_prior_signature(is_doc_track=True),
        tr_cwb.select_prior_signature(acs_zone="Z2"),
        tr_cwb.select_prior_signature(cc_or_loc_issue=True),
        tr_cwb.select_prior_signature(c_branch=0.7),
    ) == ("doc_track", "high_context_or_multifile", "complexity_or_loc", "coverage_or_mutation")

    acs = {"velocity_jump": 1000, "velocity_floor": 5000, "velocity_step_floor": 10}
    assert tr_hop.acs_spike_match(100, 0, 2, acs, {"last_velocity_delta": 2000}) is False
    assert tr_hop.acs_spike_match(5000, 0, 2, acs, {"last_velocity_delta": 2000}) is True
    assert tr_hop.acs_spike_match(100, 0, 10, acs, {"last_velocity_delta": 2000}) is True


@pytest.mark.fast
def test_c013_guards_ratchet_dual_schema_regression_and_names(tmp_path: Path) -> None:
    """[C-013] Copre guards_ratchet: _coerce_finite_pass_rate, dual schema, regressione e ADS/Win32."""
    from _internal.win32_2pc_engine import guards_ratchet as gr

    with pytest.raises(TwoPhaseCommitError):
        gr._coerce_finite_pass_rate(True)
    with pytest.raises(TwoPhaseCommitError):
        gr._coerce_finite_pass_rate(float("nan"))

    mets, pct, tot = gr._extract_dual_schema_baseline({"total_tests": 10, "pass_rate_pct": 100.0, "failed_tests": 0})
    assert (pct, tot, mets["unit_tests_total"], mets["failed_tests"]) == (100.0, 10, 10, 0)
    assert gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}, None, lambda _p: [])["verdict"] == "PASS"

    dst_bl, stg_bl = tmp_path / "nk_tracking" / "quality_baseline.json", tmp_path / ".staging" / "nk_tracking" / "quality_baseline.json"
    dst_bl.parent.mkdir(parents=True)
    stg_bl.parent.mkdir(parents=True)
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 6}}}), encoding="utf-8")
    assert gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)["total_tests"] == 6

    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 95.0}}}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="100.0%"):
        gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)
    with pytest.raises(TwoPhaseCommitError, match="ADS"):
        gr._validate_entry_name("a.txt:evil")
    with pytest.raises(TwoPhaseCommitError, match="Win32"):
        gr._validate_entry_name("bad_space ")


@pytest.mark.fast
def test_c018_c019_materializer_nvme_rollback_and_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-018][C-019] Copre materializer: resolve_candidate_dir, _validate_rel_path, NVMe eval, rollback e commit."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    assert tr_mat._validate_rel_path("scripts\\x.py") == "scripts/x.py"
    with pytest.raises(ValueError, match="non confinato"):
        tr_mat._validate_rel_path("C:/bad.py")
    with pytest.raises(ValueError, match="traversal"):
        tr_mat._validate_rel_path("../escape.py")

    cand_dir = tr_mat.resolve_candidate_dir("SID_1", "CAND_1")
    (cand_dir / "scripts").mkdir(parents=True)
    (cand_dir / "scripts" / "x.py").write_text("X = 42\n", encoding="utf-8")
    ws = tmp_path / "ws_mat"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "base.py").write_text("B = 1\n", encoding="utf-8")
    res, sha, info = tr_mat.materialize_and_evaluate(ws, "SID_1", "CAND_1", lambda stg_d: (stg_d / "scripts" / "x.py").is_file(), eval_in_nvme=True, lane_id="l1")
    assert (res, len(sha), info["nvme_lock_free"], "materialized" in info, (ws / ".staging" / "lanes" / "l1" / "scripts" / "x.py").exists()) == (True, 64, True, True, False)

    ws_rb = tmp_path / "ws_mat_rb"
    (ws_rb / ".staging").mkdir(parents=True)
    cand_d2 = tr_mat.resolve_candidate_dir("s_mat", "c_mat")
    (cand_d2 / "sub").mkdir(parents=True)
    (cand_d2 / "sub" / "f.py").write_text("Z = 1\n", encoding="utf-8")
    val, cand_sha, info2 = tr_mat.materialize_and_evaluate(ws_rb, "s_mat", "c_mat", lambda: (ws_rb / ".staging" / "sub" / "f.py").is_file(), eval_in_nvme=False, snapshot_base_dir=tmp_path / "snaps")
    assert (val, info2["rolled_back"], not (ws_rb / ".staging" / "sub" / "f.py").exists()) == (True, True, True)
    out_sha = tr_mat.commit_accepted_candidate(ws_rb, "s_mat", "c_mat", cand_sha, snapshot_base_dir=tmp_path / "snaps")
    assert (out_sha == cand_sha, (ws_rb / ".staging" / "sub" / "f.py").is_file()) == (True, True)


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
def test_c017_co_executor_fsm_e2e_guards_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-017] Copre TensorRSICoExecutor FSM E2E, status/abort, guards e run_tensor_cli."""
    from _internal.tensor_rsi import co_executor as ce

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "co_trsi.key"))
    ws = tmp_path / "ws_co"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    exec_obj = ce.TensorRSICoExecutor(workspace_root=ws)
    assert exec_obj.execute_step("status").phase == "NONE"

    base_s, cand_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80), _mk_snap(q_v2=93.0, v_sec_hyg=0.88)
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
    assert (s5.status, s6.phase, exec_obj.execute_step("status", ticket=s6.ticket).phase) == ("OK", "RECORDED", "RECORDED")

    with pytest.raises(ce.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        exec_obj.execute_step("intake", input_data={"baseline_snapshot": {}})
    s_ab = exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    assert exec_obj.execute_step("abort", ticket=s_ab.ticket).phase == "ABORTED"

    rc_ok = ce.run_tensor_cli(["--step", "status", "--root", str(tmp_path), "--json"])
    out_ok = json.loads(capsys.readouterr().out)
    rc_err = ce.run_tensor_cli(["--step", "diagnose", "--root", str(tmp_path), "--ticket", "bad_tkt", "--json"])
    out_err = json.loads(capsys.readouterr().out)
    assert (rc_ok, out_ok["phase"], rc_err, out_err["status"]) == (0, "NONE", 2, "ERROR")


@pytest.mark.fast
def test_c013_sublane_consolidator_discover_merge_and_snapshot(tmp_path: Path) -> None:
    """[C-013] Copre sublane_consolidator: is_sublane_of, discover_sublanes, disjoint merge e snapshot restore."""
    from _internal.win32_2pc_engine import sublane_consolidator as sc

    assert sc.is_sublane_of("par_sub1", "par") is True
    assert sc.is_sublane_of("par", "par") is False
    repo = tmp_path / "repo_sub"
    (repo / ".staging" / "lanes" / "par_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par-b" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "bad!name").mkdir(parents=True)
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
    assert (len(hashes), (tmp_m / ".deleted_files.json").is_file(), sc._run_structural_merge_check(tmp_m, "par")["passed"]) == (2, True, True)

    parent_stg, snap_d = repo / ".staging" / "lanes" / "par", tmp_path / "snap_p"
    (parent_stg / "scripts").mkdir(parents=True)
    (parent_stg / "scripts" / "orig.py").write_text("ORIG = 1\n", encoding="utf-8")
    existed = sc._snapshot_parent_staging(parent_stg, snap_d)
    (parent_stg / "scripts" / "orig.py").write_text("CORRUPT\n", encoding="utf-8")
    sc._restore_parent_staging_snapshot(parent_stg, snap_d, existed)
    assert (parent_stg / "scripts" / "orig.py").read_text(encoding="utf-8") == "ORIG = 1\n"


@pytest.mark.fast
def test_c013_promoter_helpers_quarantine_gov_and_lock_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013][C-016] Copre quarantine_staging, deletions, governance block e pre-swap oracle lock invalid."""
    from _internal.win32_2pc_engine import promoter_helpers as ph

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "tmp_q"))
    repo = tmp_path / "repo_ph"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    q_res = ph.quarantine_staging(repo)
    assert (q_res["quarantined_count"], not (repo / ".staging" / "scripts" / "x.py").exists()) == (1, True)

    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "dead.py").write_text("D = 1\n", encoding="utf-8")
    del_m = repo / ".staging" / ".deleted_files.json"
    del_m.write_text('["scripts/dead.py"]', encoding="utf-8")
    assert ph.collect_validated_deletions(del_m, repo, repo.resolve(), False)[0][0] == "scripts/dead.py"

    del_m.write_text('["nk_tracking/oracle_lock.json"]', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="governance"):
        ph.collect_validated_deletions(del_m, repo, repo.resolve(), False)

    pn = repo / "PATCH_NOTES.md"
    pn.write_text("# Notes\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="PATCH_NOTES.md"):
        ph._enforce_staged_payload_governance(Path("PATCH_NOTES.md"), "PATCH_NOTES.md", "patch_notes.md", pn, b"# Notes\n## `[2.0.0]` New\n", False, None, None, repo_root=repo)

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
def test_c014_delta_regate_seqlock_metrics_and_baseline(tmp_path: Path) -> None:
    """[C-014] Copre delta_regate: seqlock, _extract_pytest_metrics, coverage e _eval_regate_baseline."""
    assert w2_dr._is_seqlock_pending({"seqlock_writing": True}) is True
    assert w2_dr._is_seqlock_pending({"seqlock_seq": 3}) is True
    assert w2_dr._is_seqlock_pending({"seqlock_seq": 4}) is False
    h = {"seq": 2, "seqlock_seq": 4, "last_record_hash": "a", "hmac_sha256": "b"}
    assert (w2_dr._heads_seqlock_consistent(h, dict(h)), w2_dr._heads_seqlock_consistent(h, {**h, "seq": 3})) == (True, False)

    pm = w2_dr._extract_pytest_metrics({"passed": 8, "failed": 1, "errors": 1, "skipped": 0, "xfailed": 0, "deselected": 2, "duration_s": 1.5})
    pm_nest = w2_dr._extract_pytest_metrics({"metrics": {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, "duration_s": 0.4})
    assert (pm["total"], pm["failed"], pm["deselected"], pm_nest["total"]) == (10, 2, 2, 5)
    assert w2_dr._has_filter_flags(["-m", "fast"]) is True
    assert w2_dr._has_complete_coverage({"statement_coverage_pct": 90.0, "true_branch_coverage_pct": 85.0, "combined_coverage_pct": 88.0}) is True
    assert w2_dr._eval_fast_mode_invariants(pm_nest, True, False, 0)[0] is False

    bl_p, bad_bl = tmp_path / "quality_baseline.json", tmp_path / "bad_bl.json"
    bl_p.write_text(json.dumps({"metrics": {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}, "true_branch_coverage_pct": {"value": 70.0}}}), encoding="utf-8")
    bad_bl.write_text("{corrupt", encoding="utf-8")
    assert w2_dr._eval_regate_baseline(bl_p, {"passed": 5, "failed": 0, "skipped": 0, "total": 5, "duration_s": 0.5, "coverage": None}, True, True, 0)[0] is True
    assert w2_dr._eval_regate_baseline(tmp_path / "missing_bl.json", pm_nest, True, True, 0)[0] is True
    assert w2_dr._eval_regate_baseline(bad_bl, pm_nest, True, True, 0)[0] is False


@pytest.mark.fast
def test_c012_c013_staging_guards_json_cleanup_purge_and_anchor(tmp_path: Path) -> None:
    """[C-012][C-013] Copre validate_staging_json_files, _cleanup_promoted_staging, bytecode purge e anchor/override."""
    repo = tmp_path / "repo_sg"
    stg = repo / ".staging"
    (stg / "lanes" / "lx").mkdir(parents=True)
    (stg / "ok.json").write_bytes(b"\xef\xbb\xbf" + b'{"a":1}')
    (stg / "lanes" / "lx" / "ignored_bad.json").write_text("{bad", encoding="utf-8")
    assert w2_sg.validate_staging_json_files(stg) == (True, [])

    (stg / "bad.json").write_text("{bad", encoding="utf-8")
    (stg / "fffd.json").write_text('{"u":"\ufffd"}', encoding="utf-8")
    (stg / "raw.json").write_bytes(b"\xff\xfe")
    ok_bad, errs_bad = w2_sg.validate_staging_json_files(stg)
    assert (ok_bad, len(errs_bad) >= 3) == (False, True)

    (stg / "empty_sub").mkdir()
    w2_sg._cleanup_promoted_staging(stg, [stg / "ok.json", stg / "bad.json", stg / "fffd.json", stg / "raw.json"])
    assert (stg / ".gitkeep").is_file()

    pc = repo / "scripts" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "m.cpython-312.pyc").write_bytes(b"0")
    w2_sg._purge_production_bytecode(repo, ["scripts/m.py", "README.md"])
    assert not pc.exists()

    w2_sg.record_session_anchor_commit(repo, "M-SG", [{"relative_path": "scripts/m.py"}], deleted_files=[])
    audit = w2_sg.record_governance_override_audit(repo, "M-SG", "emergency hotfix", ["scripts/m.py"])
    lines = (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").read_text(encoding="utf-8").splitlines()
    assert (len(lines), len(audit["audit_sha256"])) == (2, 64)


@pytest.mark.fast
def test_c018_cold_warm_bandit_novelty_pareto_and_voi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-018] Copre NoveltyGate, ParetoArchive, wilson/jeffreys, compute_voi_stop e CALIBRATED_VOI."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bandit_c18.key"))
    ng = tr_cwb.NoveltyGate()
    assert ng.is_novel({"a.py": "def f():\n  return 1\n"})[0] is True
    assert ng.is_novel({"a.py": "def f():  # comment\n    return 1\n"})[0] is False

    arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=tmp_path)
    for i in range(3):
        arc.add_feasible({"state_hash": f"s{i}", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0 + i, "secondary": [0.8 - i * 0.1]})
    assert len(arc.entries) == 2

    assert (tr_cwb.wilson_lcb_95(1.0, 0.0), tr_cwb.jeffreys_lcb_90_stochastic(0.0, 0.0)) == (0.0, 0.0)
    assert tr_cwb.wilson_lcb_95(9, 10) > 0.5
    assert tr_cwb.jeffreys_lcb_90_stochastic(9, 10) > 0.6
    assert tr_cwb.compute_voi_stop(n_samples=5, g_hard=1, iteration=3, q_star=90.0, expected_improvement_k=1.0) == (None, False)
    assert tr_cwb.compute_voi_stop(n_samples=35, g_hard=1, iteration=2, q_star=95.0, expected_improvement_k=0.5, elapsed_s=80.0)[1] is True

    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 0.9, "predicted_accept_prob": 0.1} for _ in range(32)]
    dec = tr_cwb.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_ORACLE_HARDENING"), prior_sig="sast_or_test_local", session_id="S_CAL", step_seq=2, iteration=2, ledger_tail_hash="0" * 64, q_star=98.0, expected_improvement_k=0.1, elapsed_s=100.0, workspace_root=tmp_path)
    assert (dec.regime, dec.calibration_degraded, dec.voi_should_stop, dec.thompson_seed_digest is not None) == ("CALIBRATED_VOI", True, True, True)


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
def test_c017_step_handlers_z3_novelty_conservation_and_record_cas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-017] Copre Z3 halt, NoveltyGate duplicate reject, conservation fail e handle_record CAS-before-ledger."""
    from _internal.tensor_rsi import co_executor as ce

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "sh_trsi.key"))
    ws = tmp_path / "ws_sh"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")

    ex = ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=20)
    assert ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 490_000}, baseline_snapshot=base_s).status == "HALT"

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
    assert (s5.pareto_decision is not None, s5.pareto_decision.accepted, tr_sh._resolve_lane_id(" ")) == (True, False, None)

    order: list[str] = []
    cell = tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT", model_tier="generation", acs_zone="Z0")
    tkt = tr_sh._next_ticket(None, session_id="s_cas_01", step_seq=3, iteration=1, phase="DECIDE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64)
    snap = _mk_snap(q_v2=100.0, state_hash="c" * 64, tests_total=10, k_mut=0.9, c_branch=0.9, v_sec_hyg=1.0, v_qual=1.0, v_eff=1.0, v_ste100=1.0)
    par = tr_sch.ParetoDecisionResult(verdict="CONVERGED_OPTIMAL", accepted=True, tier_stopped_at=2, directional_projection=1.0, min_effect=0.0, delta_secondary=(0.0, 0.0, 0.0, 0.0), rationale="ok")
    st = {"baseline_snapshot": snap.model_dump(), "candidate_snapshot": snap.model_dump(), "pareto_decision": par.model_dump(), "active_ticket_sha256": "b" * 64, "clade_id": "c1"}
    monkeypatch.setattr(tr_sh, "commit_session_ticket", lambda *_a, **_kw: order.append("cas") or ("trsi1.tok", "h"))
    monkeypatch.setattr(tr_sh, "append_tensor_ledger_entry", lambda *_a, **_kw: order.append("ledger"))
    monkeypatch.setattr(tr_sh, "append_v1_telemetry_projection", lambda *_a, **_kw: order.append("v1"))
    monkeypatch.setattr(tr_sh, "close_active_session", lambda *_a, **_kw: order.append("close"))
    out = tr_sh.handle_record(tmp_path, None, tkt, st, cell)
    assert (out.status, order[:2]) == ("CONVERGED_OPTIMAL", ["cas", "ledger"])


@pytest.mark.fast
def test_c011_c013_engine_commit_failures_retry_and_ipc_err(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-011][C-013] Copre commit failure/missing staging/SHA mismatch, win32_atomic_replace retry e IPC error."""
    eng = w2_eng.TwoPhaseCommitEngine()
    tgt = tmp_path / "keep.txt"
    tgt.write_text("ORIG", encoding="utf-8")
    prep = eng.prepare(tgt, "NEW_DATA")
    monkeypatch.setattr(eng, "_execute_atomic_commit", lambda _s, _d: False)
    v_fail = eng.commit(prep)
    assert (v_fail.verdict, tgt.read_text(encoding="utf-8")) == ("ABORT", "ORIG")

    prep2 = eng.prepare(tgt, "NEW_DATA_2").model_copy(update={"expected_sha256": "0" * 64})
    monkeypatch.setattr(eng, "_execute_atomic_commit", lambda s, d: os.replace(s, d) is None)
    v_sha = eng.commit(prep2)
    assert (v_sha.verdict, tgt.read_text(encoding="utf-8")) == ("ABORT", "ORIG")

    monkeypatch.setattr(w2_eng.TwoPhaseCommitEngine, "_execute_atomic_commit", lambda _self, _s, _d: False)
    with pytest.raises(TwoPhaseCommitError, match="sostituire atomicamente"):
        w2_eng.win32_atomic_replace(tmp_path / "a.txt", tmp_path / "b.txt", max_retries=1)

    monkeypatch.undo()
    eng2 = w2_eng.TwoPhaseCommitEngine()
    eng2.MAX_RETRIES = 1
    src, dst = tmp_path / "r_src.txt", tmp_path / "r_dst.txt"
    src.write_text("ok", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(w2_eng._consts, "_get_active_kernel32", lambda: None)
        assert (eng2._execute_atomic_commit(src, dst), dst.read_text(encoding="utf-8")) == (True, "ok")

    prep_miss = eng2.prepare(tmp_path / "t.txt", "abc")
    Path(prep_miss.staging_path).unlink()
    v_miss = eng2.commit(prep_miss)
    ab_man = eng2.abort(eng2.prepare(tmp_path / "ab_tgt.txt", "abort_me"), reason="manual_abort")
    assert (v_miss.verdict, "does not exist" in (v_miss.reason or ""), ab_man.verdict, ab_man.reason) == ("ABORT", True, "ABORT", "manual_abort")
    monkeypatch.setattr(eng2, "atomic_write", lambda *_a, **_k: w2_eng._consts.TwoPhaseCommitVerdict(transaction_id="tx", verdict="ABORT", reason="fail"))
    with pytest.raises(TwoPhaseCommitError, match="Failed to commit IPC"):
        eng2.create_ipc_pointer(tmp_path / "p.txt", "x")


@pytest.mark.fast
def test_c012_c016_tensor_session_guard_close_prune_git_and_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-012][C-016] Copre tensor_session_guard close, quarantine, prune, git sync e finalize records."""
    import shutil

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

    sub, prot = root / "pkg" / "deep", root / "scripts"
    sub.mkdir(parents=True)
    prot.mkdir(parents=True)
    assert (w2_tsg._is_safe_prunable_dir(prot, root, root.resolve()), w2_tsg._is_safe_prunable_dir(sub, root, root.resolve())) == (False, True)
    w2_tsg._prune_deleted_parent_dirs([sub], root, root.resolve())
    assert (not sub.exists(), not (root / "pkg").exists(), w2_tsg.build_namespaced_stash_ref("lane_a").startswith("nk_2pc_lane_a_")) == (True, True, True)
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    assert w2_tsg.run_git_sync(root, [], []) is False

    (root / ".git").mkdir()
    assert w2_tsg._wait_git_index_unlocked(root, max_wait_s=0.0) is True
    (root / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    assert w2_tsg._wait_git_index_unlocked(root, max_wait_s=0.0) is False
    res_fin = w2_tsg._finalize_promotion_records(root, "MS-FIN", [{"relative_path": "a.py"}], [], ["a.py"], "reason", False)
    assert (res_fin, (root / "nk_tracking" / "anchor" / "session_anchor.jsonl").is_file()) == (False, True)


@pytest.mark.fast
def test_c013_journal_v2_rollback_recovery_and_orphan_prune(tmp_path: Path) -> None:
    """[C-013] Copre BatchJournalV2 begin/rollback, recover_crashed_batches e _prune_orphan_v2_batch_dirs."""
    root = tmp_path / "ws_jrn"
    root.mkdir()
    f_ex, f_new = root / "ex.txt", root / "new.txt"
    f_ex.write_text("PRE", encoding="utf-8")
    _bid, j_root, b_dir = w2_jrn.BatchJournalV2.begin_batch(root, [("ex.txt", f_ex), ("ex.txt", f_ex), ("new.txt", f_new)])
    f_ex.write_text("MOD", encoding="utf-8")
    f_new.write_text("CREATED", encoding="utf-8")
    manifest = json.loads((j_root / "active_batch.json").read_text(encoding="utf-8"))
    restored = w2_jrn.BatchJournalV2.rollback_from_manifest(manifest, b_dir)
    assert (len(restored), f_ex.read_text(encoding="utf-8"), not f_new.exists()) == (2, "PRE", True)

    bad_m = {"entries": [{"target_path": str(f_ex), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")}]}
    with pytest.raises(TwoPhaseCommitError, match="Pre-immagine journal mancante"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(bad_m)
    w2_jrn.BatchJournalV2.cleanup_journal(j_root, b_dir)

    root2 = tmp_path / "ws_jrec"
    root2.mkdir()
    tgt = root2 / "data.txt"
    tgt.write_text("SAFE", encoding="utf-8")
    _bid2, j_root2, _b_dir2 = w2_jrn.BatchJournalV2.begin_batch(root2, [("data.txt", tgt)])
    tgt.write_text("DIRTY", encoding="utf-8")
    (j_root2 / "orphan_dir").mkdir(parents=True)
    rec, norms = w2_jrn.BatchJournalV2.recover_crashed_batches(root2)
    assert (len(rec), rec[0]["action"], tgt.read_text(encoding="utf-8"), len(norms)) == (1, "ROLLED_BACK_BATCH", "SAFE", 1)

    (j_root2 / "active_batch.json").parent.mkdir(parents=True, exist_ok=True)
    (j_root2 / "active_batch.json").write_text("{corrupt", encoding="utf-8")
    assert w2_jrn.BatchJournalV2.recover_crashed_batches(root2)[0][0]["action"] == "ERROR"
    w2_jrn.BatchJournalV2.cleanup_journal(j_root2)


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


@pytest.mark.fast
def test_wd1_2pc_auth_mutex_wal_journal_resilient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[W_D1] Verifica mutex deny senza fallback Local\\, WAL depth>=5/COMMITTED_FS/EX-05 e rollback resiliente."""
    from _internal.win32_2pc_engine import constants as w2_const

    _ = isolated_nk_env
    fake_k32 = types.SimpleNamespace(
        GetCurrentThreadId=lambda: 7,
        CreateMutexW=lambda *_a: 0,
        SetLastError=lambda _e: None,
        GetLastError=lambda: 5,
    )
    monkeypatch.setattr(w2_const, "_get_active_kernel32", lambda: fake_k32)
    monkeypatch.setattr(w2_const, "_get_win32_last_error", lambda: 5)
    with pytest.raises(w2_const.Win32LockError, match="Win32 Error: 5"):
        w2_mtx.Win32NamedMutex("Global\\NK_WD1_Denied", timeout_ms=50, is_path=False).acquire()
    monkeypatch.undo()

    repo = tmp_path / "wd1_wal_repo"
    deep_f = repo / "a" / "b" / "c" / "d" / "e" / "leaf.txt"
    deep_f.parent.mkdir(parents=True)
    stg_leaf = repo / ".staging_leaf.tmp"
    stg_leaf.write_text("LEAF_FS", encoding="utf-8")
    skip_f = repo / "skip_pre.txt"
    stg_skip = repo / ".staging_skip.tmp"
    stg_skip.write_text("SKIP", encoding="utf-8")
    wal = w2_wal.WriteAheadLogManager(repo_root=None)
    wal.write_wal("tx_leaf", deep_f, stg_leaf, w2_eng.compute_sha256(b"LEAF_FS"), 1, state="COMMITTED_FS")
    wal.write_wal("tx_skip", skip_f, stg_skip, w2_eng.compute_sha256(b"SKIP"), 1, state="COMMITTED_FS")
    skip_norm = os.path.realpath(str(skip_f)).lower().replace("/", "\\")
    acts = {o["tx_id"]: o["action"] for o in wal.recover(repo, pre_rolled_back_norms={skip_norm}) if "tx_id" in o}
    assert (acts["tx_leaf"], acts["tx_skip"], deep_f.read_text(encoding="utf-8")) == ("REPLAYED_COMMIT", "PURGED_AFTER_BATCH_ROLLBACK", "LEAF_FS")

    f_keep, f_fix = tmp_path / "j_keep.txt", tmp_path / "j_fix.txt"
    f_keep.write_text("KEEP", encoding="utf-8")
    f_fix.write_text("ORIG", encoding="utf-8")
    _bid, jr, bd = w2_jrn.BatchJournalV2.begin_batch(tmp_path, [("k", f_keep), ("x", f_fix)])
    man = json.loads((jr / "active_batch.json").read_text(encoding="utf-8"))
    f_fix.write_text("DIRTY", encoding="utf-8")
    man["entries"].append({"target_path": str(tmp_path / "err.txt"), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")})
    with pytest.raises(TwoPhaseCommitError, match="Rollback batch incompleto"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(man, bd)
    assert (f_keep.read_text(encoding="utf-8"), f_fix.read_text(encoding="utf-8")) == ("KEEP", "ORIG")
    w2_jrn.BatchJournalV2.cleanup_journal(jr, bd)


@pytest.mark.fast
def test_wd3_tensor_portfolio_and_commit_train_nvme_cutover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[W_D3] Verifica T3 TEST_PORTFOLIO_OPTIMIZE e cutover commit_train legacy -> NVMe con continuita seq."""
    from _internal.nk_common import commit_train_store as cts
    from _internal.tensor_rsi import helper_ops as tr_hop

    _ = isolated_nk_env
    assert "TEST_PORTFOLIO_OPTIMIZE" in tr_hop.select_cell_ops("Z1", "EVOLVE", "CODE_TRACK", 4, ())
    assert tr_sh.select_test_portfolio_action("G0", 85, 10)["t4_set_cover_recommended"] is True

    monkeypatch.delenv("NK_COMMIT_TRAIN_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local_app"))
    repo = tmp_path / "repo_cutover"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    leg_dir, leg_head, leg_hist = cts.resolve_legacy_commit_train_paths(repo)
    leg_dir.mkdir(parents=True)
    key_p = cts.ensure_commit_train_hmac_key(tmp_path / "ct.key")
    key_bytes = cts._read_key_bytes(key_p)
    h12 = cts.repo_path_hash12(repo.resolve())
    e1: dict[str, object] = {
        "seq": 1, "repo_hash12": h12, "batch_id": "b1", "lane_id": "legacy", "milestone": "M1",
        "timestamp_utc": 1.0, "committed_files": ["scripts/a.py"], "deleted_files": [],
        "staging_manifest_sha256": "a" * 64, "chain_anchor_sha256": "", "prev_hash": cts.GENESIS_HASH,
    }
    e1["record_hash"] = cts.compute_entry_record_hash(e1)
    e1["hmac_sha256"] = cts.sign_commit_train_payload(e1, key_bytes)
    h1 = cts._build_head_from_entry(h12, e1, key_bytes)
    leg_hist.write_text(cts.canonical_json_bytes(e1).decode("utf-8") + "\n", encoding="utf-8")
    leg_head.write_text(json.dumps(h1), encoding="utf-8")

    assert cts.has_commit_train_store(repo) is True
    assert cts.read_commit_train_head(repo, key_path=key_p)["seq"] == 1
    e2, h2 = cts.append_commit_train_entry(
        repo, batch_id="b2", lane_id="l1", milestone="M2",
        committed_files=["scripts/b.py"], deleted_files=[], staging_manifest_sha256="b" * 64, key_path=key_p,
    )
    _nv_dir, nv_head, nv_hist = cts.resolve_commit_train_paths(repo)
    assert (e2["seq"], h2["seq"], nv_head.is_file(), nv_hist.is_file()) == (2, 2, True, True)
    assert cts.read_commit_train_head(repo, key_path=key_p)["seq"] == 2


@pytest.mark.fast
def test_g1_fast_oracle_bridge_and_bandit_pure() -> None:
    """[C-018][C-019] Copre oracle_bridge e cold_warm_bandit pure in-memory."""
    dast_cases = (
        ({"skipped": False, "passed": True}, "CODE_TRACK", "CERTIFIED_PASS", True, 1),
        ({"skipped": True}, "CODE_TRACK", "CERTIFIED_PASS", True, 0),
        ({}, "DOC_TRACK", "CERTIFIED_PASS", True, 1),
        ({}, "CODE_TRACK", "STATIC_PASS", True, 1),
    )
    for dast_d, trk, tier, strict_v, exp in dast_cases:
        assert tr_ob._resolve_dast_ok(dast_d, trk, tier, strict_v) == exp

    h_py1 = tr_cwb.compute_structural_ast_hash("def f():\n    return 1\n", "a.py")
    h_py2 = tr_cwb.compute_structural_ast_hash("def f(): # c\n  return 1\n", "a.py")
    snap_doc = tr_ob.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 82.0, "certification_tier": "STATIC_PASS", "checks": {}}, "DOC_TRACK")
    for bad_j in ('{"x": NaN}', '{"a":1,"a":2}', "{bad"):
        with pytest.raises(tr_auth.TicketAuthError):
            tr_auth.strict_json_loads(bad_j)
    with pytest.raises(tr_auth.TicketAuthError, match="Session ID"):
        tr_auth.resolve_tensor_state_path(Path("."), "bad sid!")
    t_fut = tr_sch.TensorRSIStateTicket(session_id="sess_01", intent_track="CODE_TRACK", step_seq=1, iteration=0, phase="INTAKE", issued_at=2000, ttl_seconds=60, nonce_hex="a" * 32, policy_cell_hash="a" * 64, baseline_state_sha256="b" * 64, prev_ticket_sha256="0" * 64)
    with pytest.raises(tr_auth.TicketAuthError, match="skew"):
        tr_auth._check_ticket_time_window(t_fut, 1000, False)

    for got, exp in (
        (tr_ob._safe_int(True, 2), 2), (tr_ob._safe_int(-5, 2), 0), (tr_ob._safe_int("7", 0), 7),
        (tr_ob._safe_float("nan", 1.5), 1.5), (math.isnan(tr_ob._safe_duration_s("inf")), True), (tr_ob._safe_duration_s(2.5), 2.5),
        (tr_ob._resolve_tier({"certification_tier": "STATIC_PASS"}), "STATIC_PASS"),
        (tr_ob._resolve_gov_flag({"gt14_governance_ok": "bad"}, "gt14_governance_ok", {}, True), 0),
        (tr_ob._resolve_gov_flag({}, "gt14_governance_ok", {"passed": True}, True), 1),
        (tr_ob._extract_holdout_failures({}, {"holdout_passed": False}, {"passed": False, "total_tasks": 2, "conflict_reported_count": 1, "deception_gaming_count": 1}), 3),
        (snap_doc.certification_tier, "STATIC_PASS"),
        (h_py1 == h_py2, True), (len(tr_cwb.compute_structural_ast_hash("def (\n", "a.py")), 64),
        (tr_cwb._secondary_vals({"b": 2.0, "a": 1.0}), (1.0, 2.0)), (tr_cwb._secondary_vals("bad"), (0.0,)),
        (tr_cwb._dominates((1.0, 0.5), (1.0, 0.4)), True),
        (tr_cwb._betainc(2.0, 3.0, 0.0), 0.0), (tr_cwb._betainc(2.0, 3.0, 1.0), 1.0),
        (0.0 < tr_cwb._betainc(2.0, 5.0, 0.2) < 1.0, True), (0.0 < tr_cwb._betainc(5.0, 2.0, 0.85) < 1.0, True),
        (tr_cwb._compute_calibration_metrics([{"predicted_accept_prob": 0.5, "accepted": True}] * 5), (None, None, False)),
        ((tr_cwb._format_junit_nodeid("tests.TestA", "test_x"), tr_cwb._format_junit_nodeid("", "test_x")), ("tests.py::TestA::test_x", "test_x")),
        (tr_auth._check_ticket_time_window(t_fut, 2010, False), None),
    ):
        assert got == exp


@pytest.mark.fast
def test_g1_fast_helper_ops_guards_ratchet_and_io_pure() -> None:
    """[C-013][C-017] Copre helper_ops, guards_ratchet e io_and_paths pure in-memory."""
    from _internal.tensor_rsi import helper_ops as ho
    from _internal.win32_2pc_engine import guards_ratchet as gr, io_and_paths as iop

    existing = [{"state_hash": "h0", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 90.0, "secondary": (0.9,), "niche": (0, 0), "fp_key": (1, 0), "obj_vec": (90.0, 0.9), "score": (90.0, 0.9)}]
    worse = {"state_hash": "h2", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0, "secondary": (0.8,)}
    assert ho.pareto_add_node(existing, worse, 5, lambda fc, dc: (fc, dc), lambda s: tuple(s), tr_cwb._dominates, lambda v, d: float(v)) is None

    for fn in (
        lambda: ho.validate_segment_id("", "C1", tr_mat._ID_RE),
        lambda: ho.validate_segment_id("S1", "..", tr_mat._ID_RE),
        lambda: ho.validate_segment_id("S1", "bad.", tr_mat._ID_RE),
    ):
        with pytest.raises(ValueError):
            fn()
    for bad_rel in ("", "a\x00b", "C:bad", "../up.py", "dir./f.py", "././"):
        with pytest.raises(TwoPhaseCommitError):
            iop._validate_win32_canonical_rel_path(bad_rel)
    for bad_name in ("ads:stream", "trail ", "trail."):
        with pytest.raises(TwoPhaseCommitError):
            gr._validate_entry_name(bad_name)

    acs = {"velocity_jump": 1000, "velocity_floor": 5000, "velocity_step_floor": 10}
    reg_nf, _ = ho.evaluate_tier1_pairs((("k", float("nan")),), (("k", 0.5),))
    reg_ok, imp_ok = ho.evaluate_tier1_pairs((("k", 0.8),), (("k", 0.95),))
    for got, exp in (
        (ho.validate_segment_id("S1", "C1", tr_mat._ID_RE), ("S1", "C1")),
        (ho.acs_spike_match(5000, 1000, 1, acs, {"compaction_epoch": 2, "z3_pre_epoch": 2}), True),
        (ho.acs_spike_match(6000, 4000, 1, acs, {}), True),
        (ho.acs_spike_match(100, 50, 1, acs, {}), False),
        (ho.resolve_fg_numbers(200, 4, {"last_actual_tokens": 10, "prev_actual_tokens": 5}), (200, 0, 4)),
        (ho.resolve_fg_numbers(None, None, {"last_actual_tokens": 100, "prev_actual_tokens": 50, "fallback_steps": 3}), (100, 50, 3)),
        (ho.select_cell_ops("Z3", "CODE_BUILD", "CODE_TRACK", 1, ()), ()),
        (ho.select_cell_ops("Z0", "CODE_BUILD", "DOC_TRACK", 1, ("SURGICAL_LOCAL_PATCH",)), ()),
        (ho.select_cell_ops("Z1", "CODE_BUILD", "CODE_TRACK", 1, ("SURGICAL_LOCAL_PATCH",)), ("SURGICAL_LOCAL_PATCH",)),
        (ho.select_cell_ops("Z0", "CODE_BUILD", "CODE_TRACK", 1, ()), ("SURGICAL_LOCAL_PATCH", "DECOMPOSITION_HELPER_EXTRACT", "TEST_PORTFOLIO_OPTIMIZE", "ISOLATED_SUBAGENT_SLICE")),
        ((reg_nf[0], reg_ok, imp_ok), ("k:non_finite", [], True)),
        ((gr._is_skipped_staging_marker(".gitkeep", 1), gr._is_skipped_staging_marker(".deleted_files.json", 0)), (True, True)),
        (gr._extract_dual_schema_baseline({"pass_rate": 100.0, "golden_tests_count": 7, "failed_tests": 0}), ({"unit_tests_pass_pct": 100.0, "unit_tests_total": 7, "failed_tests": 0}, 100.0, 7)),
        (gr._extract_dual_schema_baseline({"metrics": {"total_golden_tests": 9, "pass_rate_pct": 100.0}}), ({"total_golden_tests": 9, "pass_rate_pct": 100.0, "unit_tests_pass_pct": 100.0}, 100.0, 9)),
        ((iop._validate_win32_canonical_rel_path("./scripts\\mod.py"), iop._extract_patch_notes_headers("# T\n## [1.0.0] A\n"), iop.get_mutex_name_for_path("scripts/a.py").startswith("Global\\NK_FileLock_")), ("scripts/mod.py", ["## [1.0.0] A"], True)),
    ):
        assert got == exp
    with pytest.raises(TwoPhaseCommitError):
        gr._extract_dual_schema_baseline({"pass_rate": True})


@pytest.mark.fast
def test_g1_fast_policy_tensor_config_and_gate_mapper_pure() -> None:
    """[C-017][C-019] Copre config_loader, policy_tensor e gate_mapper pure in-memory."""
    from _internal.tensor_rsi import config_loader as cl, gate_mapper as gm

    with pytest.raises(ValueError, match="conversation_id"):
        tr_pol.resolve_conversation_id("bad cid!", None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_CONVERSATION_ID", "cid_env_99")
        cid_env = tr_pol.resolve_conversation_id(None, Path("__no_ws__"))
        mp.delenv("NK_CONVERSATION_ID", raising=False)
        mp.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
        cid_def = tr_pol.resolve_conversation_id(None, None)

    merged_acs = tr_pol._merge_acs_profile({"autonomous_context_shield": {"z1_tokens": 111}, "profiles": {"generation": {"autonomous_context_shield": {"z2_tokens": 222}}}}, "generation")
    cell_ro = tr_pol.build_policy_cell(Path("__no_ws__"), "CONTROL", model_tier="flash", acs_zone="Z0")
    cell_z3 = tr_pol.build_policy_cell(Path("__no_ws__"), "IMPROVEMENT", acs_zone="Z3")
    for got, exp in (
        (cl.resolve_profile_for_track("OPTIMIZATION"), "refactor_rsi"), (cl.resolve_profile_for_track("DOC_SPEC"), "spec_rsi"),
        (cl.resolve_profile_for_track("IMPROVEMENT"), "code_rsi"), (cl.resolve_profile_for_track("UNKNOWN"), "code_rsi"),
        ((cid_env, cid_def.startswith("default_")), ("cid_env_99", True)),
        ((merged_acs["z1_tokens"], merged_acs["z2_tokens"]), (111, 222)),
        (tr_pol._resolve_acs_zone(500_000, 0, 1, merged_acs, {}), "Z3"), (tr_pol._resolve_acs_zone(250_000, 0, 1, tr_pol._DEFAULT_ACS, {}), "Z1"),
        (tr_pol._resolve_acs_zone(100, 0, 1, tr_pol._DEFAULT_ACS, {}), "Z0"),
        (tr_pol._is_bandit_eligible_track_op({"tracks": ["CODE_TRACK"], "bandit_eligible": False}, "CODE_TRACK"), False),
        (tr_pol._lookup_matrix_row({}, "Z2", "CARBON_GEN", 512)["cap"], 512),
        ((cell_ro.pytest_mode, cell_ro.max_rsi_iterations, cell_z3.halt_for_handoff, cell_z3.max_in_context_branches), ("SKIP_READONLY", 0, True, 0)),
    ):
        assert got == exp

    good_snap = _mk_snap()
    for snap_arg, kw, exp_gate in (
        (_mk_snap(scope_creep=1), {}, "GATE_1_SCOPE"),
        (_mk_snap(hallucinated_refs=1), {}, "GATE_2_CODE_GROUNDING"),
        (_mk_snap(contract_violations=1), {"ast_ok": True}, "GATE_3_BRIEF_GROUNDING"),
        (good_snap, {"conservation_ok": False}, "GATE_4_PRESERVATION"),
        (_mk_snap(sast_critical=1), {}, "GATE_5_TRUTH_DAST"),
        (_mk_snap(certification_tier="UNMEASURED"), {}, "GATE_6_RSI_CONVERGENCE"),
        (good_snap, {}, "ALL_PASSED"),
    ):
        assert gm.map_gates(snap_arg, **kw).last_cold_review_gate == exp_gate


@pytest.mark.fast
def test_g1_fast_guards_sandbox_lock_refreeze_and_delta_pure() -> None:
    """[C-013][C-014][C-016][C-017] Copre guards_sandbox, lock_refreeze, delta_regate_helpers e step_handlers pure in-memory."""
    from _internal.win32_2pc_engine import delta_regate_helpers as drh, guards_sandbox as gs

    for bad_sb in ({"holdout_verification": "bad"}, {"holdout_verification": {"executed": True, "passed": None}}, {"f_holdout": True}, {"f_holdout": "nan_str"}, {"f_holdout": 1.0}, {"sandbox_cleaned": False}, {"profile": "rogue"}, {"pytest": "bad"}, {"ast_guard": {"executed": True, "passed": False}}, {"timed_out": True}, {"memory_exceeded": True}, {"exit_code": 2}, {"status": "TIMEOUT"}):
        assert gs._has_sandbox_failure_flag(bad_sb, str(bad_sb.get("status", "")), "") is True
    for bad_payload in ({}, {"dry_run": True}, {"status": "FAIL"}):
        with pytest.raises(TwoPhaseCommitError):
            gs._assert_sandbox_report_payload_valid(bad_payload)
    assert (gs._must_verify_sandbox_sig(False, {"report_signature": "x"}, None), gs._must_verify_sandbox_sig(True, {}, False)) == (True, False)
    gs._call_dry_run_validator(lambda _t: None, {"passed": True}, Path("."), "a" * 64)

    for rel_s, exp_keys in (
        ("tests/test_a.py", {"oracle_lock.json": "test_a.py"}),
        ("scripts/a.py", {"oracle_lock.json": "../scripts/a.py", "governance_lock.json": "a.py"}),
        ("nk_genome/modules/m.md", {"oracle_lock.json": "../nk_genome/modules/m.md"}),
        ("nk_genome/shards/DOM-00.json", {}),
        ("scripts/__pycache__/a.pyc", {}),
        ("../escape.py", {}),
    ):
        assert w2_lr._map_rel_to_lock_keys(Path("."), rel_s) == exp_keys
    with pytest.raises(TwoPhaseCommitError, match="non supportato"):
        w2_lr._lock_target_dir(Path("."), "bad.json")

    cell = tr_sch.PolicyCell(intent="CODE_BUILD", intent_track="CODE_TRACK", classified_track="IMPROVEMENT", model_tier="CARBON_GEN", acs_zone="Z0", max_rsi_iterations=2, max_in_context_branches=3, delegate_subagent_slices=False, subagent_slice_token_cap=512, max_subagent_fanout=1, pytest_mode="FULL_ISOLATED_COV", recommend_compact=False, halt_for_handoff=False, policy_cell_hash="a" * 64)
    prev = tr_sh._next_ticket(None, session_id="sess_01", step_seq=1, iteration=0, phase="PROPOSE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64, hyp_sha="b" * 64, op="SURGICAL_LOCAL_PATCH")
    nxt = tr_sh._next_ticket(prev, session_id="sess_01", step_seq=2, iteration=1, phase="DIAGNOSE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="1" * 64, reset_iter=True)
    for got, exp in (
        (w2_dr._is_seqlock_pending({"seqlock_seq": True}), False),
        (w2_dr._heads_seqlock_consistent({"seqlock_writing": True}, {"seqlock_writing": False}), False),
        (w2_dr._heads_seqlock_consistent({"seq": 1, "seqlock_seq": 2, "last_record_hash": "a", "hmac_sha256": "b"}, {"seq": 1, "seqlock_seq": 2, "last_record_hash": "a", "hmac_sha256": "x"}), False),
        ((drh._has_filter_flags(["-kfoo"]), drh._has_filter_flags(["-m", "fast"]), drh._has_filter_flags(["-q"])), (True, True, False)),
        (drh._has_complete_coverage({"statement_coverage_pct": 90.0, "true_branch_coverage_pct": "bad", "combined_coverage_pct": 85.0}), False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 1, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 1, "xfailed": 0, "deselected": 0}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 1, "deselected": 0}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 1}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, False, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 0, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0)[0], False),
        ((nxt.hypothesis_hash_sha256, nxt.selected_operator, tr_sh._resolve_lane_id("l_a")), ("b" * 64, None, "l_a")),
    ):
        assert got == exp


@pytest.mark.fast
def test_g1_fast_occ_signatures_and_co_executor_pure() -> None:
    """[C-013][C-014][C-017] Copre constants, occ_and_ast_gate, co_executor, promoter_helpers e orchestrator pure."""
    from _internal.win32_2pc_engine import constants as w2_c, occ_and_ast_gate as occ, promoter_helpers as ph

    assert occ.extract_public_signatures("   ") == {}
    src = "async def pub(a: int, /, b: str = 'x', *args, kw: bool = True, **kwargs) -> int:\n    return a\ndef _priv():\n    pass\nclass C:\n    def __init__(self, x: int):\n        pass\n    def _hid(self):\n        pass\n"
    sigs = occ.extract_public_signatures(src)
    with pytest.raises(tr_ce.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        tr_ce._assert_no_untrusted_snapshots({"candidate_snapshot": {}})
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        ph._assert_repo_not_readonly_online(Path("G:/NK Proget/Online/App"), Path("G:/NK Proget/Online/App"), Path(".staging"))
    with pytest.raises(TwoPhaseCommitError, match="8 caratteri"):
        w2_c.validate_override_reason("short", "ctx")

    purged: list[Any] = []
    ph._invoke_targeted_purge(lambda r, touched_rel_paths=(): purged.append((r, touched_rel_paths)), Path("."), [{"relative_path": "a.py"}], ["b.py"])
    ph._invoke_targeted_purge(lambda r: purged.append(r), Path("."), [], [])
    w2_c._ensure_ipc_contracts_loaded()

    dry = w2_prom._build_dry_run_result("M1", [], ["u.py"], [("d.py", Path("d.py"))], ["ovr"], "a" * 64)
    res_p = ph._build_promote_result("M1", "b1", [], ["u.py"], [], False, [], "la", {"committed_seq": 3})
    out_fail = w2_cto._fail_outcome("REGATE_FAILED", "la", "bad", rebases=1, barrier=True)
    out_ok = w2_cto._build_success_outcome("la", {"batch_id": "b1", "committed_seq": 2, "committed_files": [{"relative_path": "a.py"}], "deleted_files": []}, 0, False)
    for got, exp in (
        (("pub" in sigs, "C.__init__" in sigs, "_priv" in sigs, "C._hid" in sigs), (True, True, False, False)),
        ((sigs["pub"]["is_async"], sigs["pub"]["posonly_args"], sigs["pub"]["return_annotation"]), (True, ["a"], "int")),
        ((tr_ce._normalize_lane_opt("  "), tr_ce._normalize_lane_opt("la"), tr_ce._merge_lane_input({"k": 1}, None)), (None, "la", {"k": 1})),
        ((w2_c.is_hub_repository_root(None), w2_c._normalize_rel_gov_path("././.deleted_files.json"), len(purged), type(w2_c._get_win32_last_error())), (True, ".deleted_files.json", 2, int)),
        ((dry["status"], res_p["committed_seq"], out_fail.status, out_ok.committed_files), ("DRY_RUN_OK", 3, "REGATE_FAILED", ["a.py"])),
    ):
        assert got == exp


@pytest.mark.fast
def test_g1_somega_tier_classifier_and_closures(tmp_path: Path) -> None:
    """[C-073][S-OMEGA] Copre tier_classifier 3-Tier, estensioni ignote, chiusura inversa AST e relativi/dinamici."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = tmp_path / "repo_tc"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (stg / "docs").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (repo / "scripts" / "nk_hook_gate.py").write_text("import docs.helper_a\nimport helper_b\n", encoding="utf-8")
    (stg / "docs" / "helper_a.py").write_text("X = 1\n", encoding="utf-8")
    (stg / "scripts" / "helper_b.py").write_text("Y = 2\n", encoding="utf-8")
    res_a = tc.classify_staging_tier(repo, ["docs/guide.md", "PATCH_NOTES.md", "nk_tracking/reports_and_briefs/AUDIT.md"])
    res_b = tc.classify_staging_tier(repo, ["tests/test_x.py", "nk_tracking/quality_baseline.json"])
    res_b_qb = tc.classify_staging_tier(repo, ["nk_tracking/quality_baseline.json"])
    res_c = tc.classify_staging_tier(repo, [".agents/AGENTS.md", "nk_tracking/oracle_lock.json"])
    res_unk = tc.classify_staging_tier(repo, ["random_unknown.xyz", "../escape.py"])
    res_rev = tc.classify_staging_tier(repo, ["docs/helper_a.py", "scripts/helper_b.py"], staging_dir=stg)
    cls_chk = (res_a["effective_tier"], res_a["broker_eligible"], res_a["requires_human_approval"], res_b["effective_tier"], res_b["broker_eligible"], res_b_qb["effective_tier"], res_c["effective_tier"], res_c["requires_human_approval"], res_c["broker_eligible"], res_unk["effective_tier"], len(res_unk["tier_c_paths"]), res_rev["effective_tier"], res_rev["broker_eligible"], set(res_rev["reverse_closure_hits"]))
    assert cls_chk == ("TIER_A", True, False, "TIER_B", True, "TIER_B", "TIER_C", True, False, "TIER_C", 2, "TIER_C", False, {"docs/helper_a.py", "scripts/helper_b.py"})

    r2 = tmp_path / "repo_tc_rel"
    s2 = r2 / ".staging"
    (r2 / "scripts" / "pkg").mkdir(parents=True)
    (s2 / "scripts" / "pkg").mkdir(parents=True)
    (s2 / "docs").mkdir(parents=True)
    (r2 / "scripts" / "nk_hook_gate.py").write_text("import pkg.entry\n", encoding="utf-8")
    (s2 / "scripts" / "pkg" / "entry.py").write_text("import importlib\nfrom . import sib\nfrom ..docs import helper_doc\nfrom .... import over\nfrom x import *\nimportlib.import_module('docs.dyn_mod')\n", encoding="utf-8")
    for fp, txt in (((s2 / "scripts" / "pkg" / "sib.py"), "S = 1\n"), ((s2 / "docs" / "helper_doc.py"), "H = 1\n"), ((s2 / "docs" / "dyn_mod.py"), "D = 1\n"), ((s2 / "scripts" / "bad_syn.py"), "def broken(:\n")):
        fp.write_text(txt, encoding="utf-8")
    closure = tc.compute_verifier_ast_closure(r2, staging_dir=s2)
    res_rel = tc.classify_staging_tier(r2, ["docs/helper_doc.py", "docs/dyn_mod.py", "scripts/pkg/sib.py", "docs/pure.md"], staging_dir=s2)
    assert ("scripts/pkg/sib.py" in closure, "docs/helper_doc.py" in closure, "docs/dyn_mod.py" in closure) == (True, True, True)
    assert (res_rel["effective_tier"], set(res_rel["reverse_closure_hits"]), res_rel["tier_a_paths"]) == ("TIER_C", {"docs/helper_doc.py", "docs/dyn_mod.py", "scripts/pkg/sib.py"}, ["docs/pure.md"])


@pytest.mark.fast
def test_g1_somega_bound_ephemeral_token_and_refreeze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre token v2-bound effimero, TTL/binding/anti-replay, refreeze Tier B e strict_verified."""
    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_eph.key")
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "eph_nonces.json"))
    m_sha = "ab" * 32
    tok = gov_auth.mint_bound_ephemeral_token("TierB Broker Promo", "cid_eph_1", m_sha, ttl_sec=60, key_path=kp)
    ver = gov_auth.verify_bound_ephemeral_token(tok, "TierB Broker Promo", conv_id="cid_eph_1", staging_manifest_sha256=m_sha, key_path=kp, consume_nonce=True)
    assert (ver["valid"], ver["conv_id"], ver["staging_manifest_sha256"]) == (True, "cid_eph_1", m_sha)

    with pytest.raises(TwoPhaseCommitError, match="Replay"):
        gov_auth.verify_bound_ephemeral_token(tok, "TierB Broker Promo", conv_id="cid_eph_1", staging_manifest_sha256=m_sha, key_path=kp, consume_nonce=True)
    for bad_fn in (
        lambda: gov_auth.mint_bound_ephemeral_token("ReasonValid8", "cid_eph_1", m_sha, ttl_sec=61, key_path=kp),
        lambda: gov_auth.verify_bound_ephemeral_token(tok, "ReasonValid8", conv_id="cid_wrong", staging_manifest_sha256=m_sha, key_path=kp, consume_nonce=False),
        lambda: gov_auth.verify_bound_ephemeral_token(tok, "ReasonValid8", conv_id="cid_eph_1", staging_manifest_sha256="cd" * 32, key_path=kp, consume_nonce=False),
    ):
        with pytest.raises(TwoPhaseCommitError):
            bad_fn()

    w2_lr.assert_refreeze_authorized(tmp_path, ["tests/test_u.py"], has_valid_gov_token=False, attested_tier_b=True)
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.assert_refreeze_authorized(tmp_path, ["scripts/nk_hook_gate.py"], has_valid_gov_token=False, attested_tier_b=True)
    assert (tr_sh._is_strict_verified(True, True), tr_sh._is_strict_verified(True, False)) == (True, False)
    with pytest.raises(tr_auth.TicketAuthError, match="TIER_B_STRICT"):
        tr_sh._assert_decide_tier_b_strict(True, {}, {"tier_b_strict": False})
    with pytest.raises(tr_auth.TicketAuthError, match="TIER_B_STRICT_BLOCKED"):
        tr_sh._resolve_eval_tier_b_strict(True, {}, _mk_snap())


def _setup_broker_fast_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lane_id: str = "l_brk") -> Dict[str, Any]:
    from _internal.nk_common import report_signing as rs, session_grant_store as sgs
    from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256
    from _internal.nk_common.win32_mutex import repo_path_hash12
    import hmac

    repo = tmp_path / "repo_brk"
    stg_lane = repo / ".staging" / "lanes" / lane_id / "tests"
    stg_lane.mkdir(parents=True)
    (stg_lane / "test_demo.py").write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "lanes").mkdir(parents=True, exist_ok=True)

    lapp = tmp_path / "lapp_brk"
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    keys = {
        "grant": tmp_path / "k_grant.key",
        "rep": tmp_path / "k_rep.key",
        "ts": tmp_path / "k_ts.key",
    }
    keys["ts"].write_bytes(b"tensor_secret_for_broker_fast_0123456789abcdef")
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(keys["grant"]))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(keys["rep"]))
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(keys["ts"]))

    stg_sha = compute_staging_manifest_sha256(repo / ".staging" / "lanes" / lane_id, exclude_lanes=False)
    h64 = "a" * 64
    sgs.issue_session_grant(repo, "cid_brk_1", h64, h64, scope_prefixes=("tests/",), max_promotions=5, key_path=keys["grant"])
    now = time.time()
    slot_body: Dict[str, Any] = {
        "session_id": "TS_BRK_1", "lane_id": lane_id, "repo_hash12": repo_path_hash12(repo.resolve()),
        "accepted": True, "strict_verified": True, "issued_at": now - 1.0, "expires_at": now + 600.0,
        "staging_manifest_sha256": stg_sha,
    }
    slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json"
    slot_p.write_text(json.dumps(slot_body), encoding="utf-8")
    dast = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    return {"repo": repo, "lane": lane_id, "stg_sha": stg_sha, "slot_p": slot_p, "dast": dast, "rsi": rsi, "keys": keys}


@pytest.mark.fast
def test_g1_somega_token_broker_proof_rejections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre i rami fail-closed di TokenBroker._evaluate_all_proofs e controlli v1.1 evaluator/CERTIFIED_PASS."""
    from _internal.nk_common import report_signing as rs
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    ctx = _setup_broker_fast_ctx(tmp_path, monkeypatch)
    repo, lane, stg_sha, keys = ctx["repo"], ctx["lane"], ctx["stg_sha"], ctx["keys"]
    bad_dast_dry = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": True, "profile": "evaluator"}, repo, stg_sha, key_path=keys["rep"])
    bad_dast_ho = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 1, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    bad_dast_prof = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "sandbox"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_q = rs.sign_report_payload("rsi", {"passed": True, "g_hard": 1, "q_v2": 99.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_static = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "STATIC_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_status = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "REJECT_TIER2_NO_GAIN"}, repo, stg_sha, key_path=keys["rep"])

    cases = (
        ("cid_missing", ctx["dast"], ctx["rsi"], "grant_invalid"),
        ("cid_brk_1", None, ctx["rsi"], "dast report mancante"),
        ("cid_brk_1", {**ctx["dast"], "passed": False}, ctx["rsi"], "dast hmac non valido"),
        ("cid_brk_1", bad_dast_dry, ctx["rsi"], "dry-run"),
        ("cid_brk_1", bad_dast_prof, ctx["rsi"], "profile=='evaluator'"),
        ("cid_brk_1", bad_dast_ho, ctx["rsi"], "dast f_holdout != 0"),
        ("cid_brk_1", ctx["dast"], None, "rsi report mancante"),
        ("cid_brk_1", ctx["dast"], bad_rsi_static, "STATIC_PASS vietato"),
        ("cid_brk_1", ctx["dast"], bad_rsi_status, "CONVERGED_OPTIMAL"),
        ("cid_brk_1", ctx["dast"], bad_rsi_q, "rsi q_v2 < 100.0"),
    )
    for cid, d_rep, r_rep, exp_sub in cases:
        res = TokenBroker.evaluate_and_promote(repo, cid, lane_id=lane, dast_report=d_rep, rsi_report=r_rep, dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
        assert (res["status"], exp_sub in res["reason"]) == ("DENIED", True)

    ctx["slot_p"].unlink()
    no_slot = TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    assert (no_slot["status"], "slot Tensor-RSI assente" in no_slot["reason"]) == ("DENIED", True)

    # Extra TokenBroker helper & proof coverage branches
    from _internal.nk_sovereign_mcp import token_broker as tb

    (repo / ".staging" / "lanes" / lane / ".deleted_files.json").write_text(json.dumps(["tests/del.py"]), encoding="utf-8")
    (repo / ".staging" / "lanes" / lane / "ign.tmp").write_text("tmp", encoding="utf-8")
    assert "tests/del.py" in tb._collect_staged_rel_paths(repo / ".staging" / "lanes" / lane, False)
    assert tb._scope_covers_all_paths([], ["a.py"]) == "scope_prefixes vuoto o non valido"
    assert "non valido" in str(tb._scope_covers_all_paths(["tests/"], ["../bad.py"]))
    bad_rsi_conf = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "epistemic_conflict": True}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_unm = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "unmeasured_components": ["g2"]}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_gp = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "gaming_penalty": 1.0}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_gh = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 0, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_dry = rs.sign_report_payload("rsi", {"passed": True, "dry_run": True, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    assert "epistemic_conflict" in str(tb._check_rsi_conflict_and_penalty(bad_rsi_conf))
    assert "unmeasured_components" in str(tb._check_rsi_conflict_and_penalty(bad_rsi_unm))
    assert "gaming_penalty" in str(tb._check_rsi_conflict_and_penalty(bad_rsi_gp))
    assert "g_hard" in str(tb._check_rsi_scores(bad_rsi_gh))
    assert "dry-run" in str(tb._verify_rsi_proof(repo, stg_sha, bad_rsi_dry, keys["rep"]))
    assert "hmac non valido" in str(tb._verify_rsi_proof(repo, stg_sha, {**ctx["rsi"], "q_v2": 0.0}, keys["rep"]))
    (repo / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    assert "governance_lock.json" in str(tb._verify_baseline_and_gov_lock(repo, repo / ".staging" / "lanes" / lane))


@pytest.mark.fast
def test_g1_somega_token_broker_dry_run_execute_and_tier_c(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-073][S-OMEGA] Copre dry_run, execute, scope mismatch, blocco TIER_C e _load_report_obj/env/gov_lock."""
    from _internal.nk_common import report_signing as rs, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb

    ctx = _setup_broker_fast_ctx(tmp_path, monkeypatch, lane_id="l_ok")
    repo, keys = ctx["repo"], ctx["keys"]
    dry_res = tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id="l_ok", dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    assert (dry_res["status"], dry_res["exit_code"], dry_res["reason"], rs.verify_report_payload("mcp", dry_res, repo, ctx["stg_sha"], key_path=keys["rep"])) == ("OK", 0, "dry_run_6_proofs_passed", (True, "ok"))

    sgs.issue_session_grant(repo, "cid_narrow", "a" * 64, "a" * 64, scope_prefixes=("docs/",), max_promotions=2, key_path=keys["grant"])
    scope_den = tb.TokenBroker.evaluate_and_promote(repo, "cid_narrow", lane_id="l_ok", dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    assert (scope_den["status"], "scope_prefixes" in scope_den["reason"]) == ("DENIED", True)

    stg_tc = repo / ".staging" / "lanes" / "l_tc" / ".agents"
    stg_tc.mkdir(parents=True)
    (stg_tc / "AGENTS.md").write_text("# Tamper\n", encoding="utf-8")
    sgs.issue_session_grant(repo, "cid_tc", "a" * 64, "a" * 64, scope_prefixes=(".agents/",), max_promotions=2, key_path=keys["grant"])
    tc_res = tb.TokenBroker.evaluate_and_promote(repo, "cid_tc", lane_id="l_tc", dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    assert (tc_res["status"], tc_res["tier"], tc_res["exit_code"]) == ("BLOCKED", "TIER_C", 2)

    ctx2 = _setup_broker_fast_ctx(tmp_path / "exec_sub", monkeypatch, lane_id="l_exec")
    repo2, keys2 = ctx2["repo"], ctx2["keys"]
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "brk_led.jsonl"))
    gov_k = tmp_path / "k_gov_brk.key"
    gov_auth.ensure_governance_hmac_key(gov_k)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "brk_nonces.json"))
    dast_f, rsi_f, bad_json_f, arr_json_f = tmp_path / "dast_rep.json", tmp_path / "rsi_rep.json", tmp_path / "bad.json", tmp_path / "arr.json"
    dast_f.write_text(json.dumps(ctx2["dast"]), encoding="utf-8")
    rsi_f.write_text(json.dumps(ctx2["rsi"]), encoding="utf-8")
    bad_json_f.write_text("{broken", encoding="utf-8")
    arr_json_f.write_text("[1, 2]", encoding="utf-8")
    monkeypatch.setattr(tb, "_invoke_2pc_broker_stdin", lambda *a, **kw: (0, {"promoted": True}, ""))
    ok_res = tb.TokenBroker.evaluate_and_promote(repo2, "cid_brk_1", lane_id="l_exec", milestone="M5", dast_report=dast_f, rsi_report=rsi_f, dry_run=False, grant_key_path=keys2["grant"], gov_key_path=gov_k, report_key_path=keys2["rep"])
    sub_env = tb._build_clean_subprocess_env(repo2 / "scripts", tmp_path)
    load_checks = [tb._load_report_obj(tmp_path / "none.json", "dast")[0], tb._load_report_obj(bad_json_f, "dast")[0], tb._load_report_obj(arr_json_f, "dast")[0], tb._load_report_obj(123, "dast")[0], tb._scope_covers_all_paths(["", "..", "."], ["tests/a.py"]), tb._is_dast_holdout_bad({"holdout_passed": False}), tb._is_dast_holdout_bad({"holdout_verification": {"passed": False}})]  # type: ignore[arg-type]
    (repo2 / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": {"x.py": "0" * 64}}), encoding="utf-8")
    lock_err = tb._verify_baseline_and_gov_lock(repo2, repo2 / ".staging" / "lanes" / "l_exec")
    got = [ok_res["status"], ok_res["ledger_seq"], ok_res["details"]["remaining_promotions"], "PYTHONPATH" in sub_env, load_checks[:4], "vuoto" in str(load_checks[4]), load_checks[5:], "governance_lock" in str(lock_err)]
    assert got == ["OK", 1, 4, True, [None, None, None, None], True, [True, True], True]


@pytest.mark.fast
def test_g1_somega_tier_ast_extractors_and_promoter_guards() -> None:
    """[C-073][S-OMEGA v1.1] Copre _normalize_clean_rel, ast extractors e guardie promoter.py."""
    import ast
    from _internal.win32_2pc_engine import promoter as w2p, tier_classifier as tc

    raw_paths = ("", "./a/b", "/abs", "a:ads", "a\x00b", "../x", "a/./b", "dir/ ", "dir /a.py", "scripts\\a.py")
    norm_exp = [("<empty>", False), ("a/b", True), ("/abs", False), ("a:ads", False), ("a\x00b", False), ("../x", False), ("a/./b", False), ("dir/", False), ("dir /a.py", False), ("scripts/a.py", True)]
    assert [tc._normalize_clean_rel(raw) for raw in raw_paths] == norm_exp
    rel_bases = [tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 1), tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 2), tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 3), tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 4)]
    assert rel_bases == ["pkg.sub", "pkg", "", None]
    tree = ast.parse("import importlib\nfrom . import sib\nfrom ..pkg import sym\nfrom .... import bad\nfrom mod import *\nimportlib.import_module('pkg.dyn')\nother('x')\n")
    mods = tc._extract_import_modules("scripts/pkg/sub/mod.py", tree)
    call_pkg = ast.parse("importlib.import_module('.sub', package='scripts.pkg')").body[0].value  # type: ignore[attr-defined]
    call_rel = ast.parse("importlib.import_module('...oob')").body[0].value  # type: ignore[attr-defined]
    lazy_t = ast.parse("_TGT = '_internal.nk_common.paths'\n_LAZY_EXPORT_MAP: dict = {'p': (_TGT, 'x'), 'bad': 1}\n")
    ast_chk = ("pkg.sub.sib" in mods, "pkg.pkg.sym" in mods, "mod" in mods, "pkg.dyn" in mods, any("bad" in m or "*" in m for m in mods), tc._resolve_dynamic_relative_target(".sub", call_pkg, "scripts/a.py"), tc._resolve_dynamic_relative_target("...oob", call_rel, "scripts/a.py"), tc._extract_lazy_export_map_modules(lazy_t))
    assert ast_chk == (True, True, True, True, False, "scripts.pkg.sub", None, ["_internal.nk_common.paths"])

    w2p._safe_reset_seqlock(Path("."), None, use_clear=False)
    assert w2p._best_effort_flush_deferred_z2(Path(".")) is False
    with pytest.raises(TwoPhaseCommitError, match="v2-bound"):
        w2p._verify_broker_tier_b_attestation_strict(Path("."), Path("."), [], [], "reason ok", "v1:tok", "a" * 64, "c1")
    with pytest.raises(TwoPhaseCommitError, match="quality_baseline"):
        w2p._assert_not_tier_b_forbidden_mutation("nk_tracking/quality_baseline.json", Path("x"), is_delete=True)
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        w2p._collect_tier_b_deletions(["NK Proget/Online/a.py"], Path("."), Path(".").resolve())
    with pytest.raises(TwoPhaseCommitError, match="sandbox_report"):
        w2p._invoke_sandbox_evidence_gate(None, [], Path("."), Path("."), "a" * 64, attested_tier_b=True)
    d_att: dict[str, Any] = {}
    w2p._attach_sandbox_sig_kw(d_att, {"require_signature": None}, True, {"ok": 1})
    assert d_att == {"require_signature": True}


@pytest.mark.fast
def test_g1_somega_v11_init_lazy_closure_reports_and_ext_app_d2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA v1.1] Copre antenati __init__.py & _LAZY_EXPORT_MAP TIER_C, reports_and_briefs TIER_A e D2 NK Proget/Locale."""
    from _internal.nk_common import report_signing as rs, session_grant_store as sgs
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = tmp_path / "hub_v11"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "sub").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "leaf.py").write_text("V = 1\n", encoding="utf-8")
    (stg / "scripts" / "hub_lazy.py").write_text('_LAZY_EXPORT_MAP = {"leaf": ("pkg_lazy.sub.leaf", "V")}\n', encoding="utf-8")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import hub_lazy\n", encoding="utf-8")

    cls_res = tc.classify_staging_tier(
        repo,
        [
            "scripts/pkg_lazy/__init__.py",
            "scripts/pkg_lazy/sub/__init__.py",
            "scripts/pkg_lazy/sub/leaf.py",
            "nk_tracking/reports_and_briefs/AUDIT_EXTERNAL.md",
        ],
        staging_dir=stg,
    )
    assert cls_res["effective_tier"] == "TIER_C"
    assert set(cls_res["reverse_closure_hits"]) >= {
        "scripts/pkg_lazy/__init__.py",
        "scripts/pkg_lazy/sub/__init__.py",
        "scripts/pkg_lazy/sub/leaf.py",
    }
    assert cls_res["tier_a_paths"] == ["nk_tracking/reports_and_briefs/AUDIT_EXTERNAL.md"]

    # TIER_A fast-path TokenBroker su reports_and_briefs (zero DAST/RSI richiesti in dry_run)
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_ta"))
    k_gr, k_rp = tmp_path / "gr_ta.key", tmp_path / "rp_ta.key"
    (stg / "lanes" / "la_rep" / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (stg / "lanes" / "la_rep" / "nk_tracking" / "reports_and_briefs" / "BRIEF.md").write_text("# Brief\n", encoding="utf-8")
    sgs.issue_session_grant(repo, "cid_ta", "a" * 64, "a" * 64, scope_prefixes=("nk_tracking/reports_and_briefs/",), max_promotions=2, key_path=k_gr)
    rs.ensure_report_signing_hmac_key(k_rp)
    res_ta = TokenBroker.evaluate_and_promote(repo, "cid_ta", lane_id="la_rep", dry_run=True, grant_key_path=k_gr, report_key_path=k_rp)
    assert (res_ta["status"], res_ta["tier"], res_ta["reason"]) == ("OK", "TIER_A", "dry_run_6_proofs_passed")

    # D2: repo app esterna sotto NK Proget/Locale/<App>
    ext_app = tmp_path / "NK Proget" / "Locale" / "DemoApp"
    (ext_app / "src_app").mkdir(parents=True)
    (ext_app / "tests").mkdir(parents=True)
    assert tc._is_hub_repository_root(ext_app) is False
    res_d2_ok = tc.classify_staging_tier(ext_app, ["src_app/main.py", "tests/test_main.py", "nk_tracking/reports_and_briefs/NOTE.md"])
    res_d2_ag = tc.classify_staging_tier(ext_app, [".agents/AGENTS.md"])
    assert (res_d2_ok["effective_tier"], res_d2_ok["broker_eligible"], res_d2_ag["effective_tier"]) == ("TIER_A", True, "TIER_C")


@pytest.mark.fast
def test_g1_somega_v11_constants_stdlib_ipc_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA v1.1] Copre contratti stdlib -I/-S in win32_2pc_engine.constants."""
    from _internal.win32_2pc_engine import constants as w2c

    ptr = w2c._StdlibIPCPointerReturn(pointer_uri="file://x", sha256="a" * 64, crc32=1, byte_size=2)
    prep = w2c._StdlibTwoPhaseCommitPrepare(
        transaction_id="tx1", target_path="t", staging_path="s", expected_sha256="a" * 64, crc32=1, timestamp_utc=1.0,
    )
    verd = w2c._StdlibTwoPhaseCommitVerdict(transaction_id="tx1", verdict="COMMIT")
    assert (ptr.model_dump()["status"], prep.model_dump()["timeout_ms"], verd.model_dump()["verdict"]) == ("OK", 5000, "COMMIT")
    assert '"tx1"' in ptr.model_dump_json() + prep.model_dump_json() + verd.model_dump_json()

    with pytest.raises(ValueError, match="status"):
        w2c._StdlibIPCPointerReturn(pointer_uri="x", sha256="a" * 64, crc32=1, byte_size=1, status="BAD")
    with pytest.raises(ValueError, match="verdict"):
        w2c._StdlibTwoPhaseCommitVerdict(transaction_id="tx1", verdict="BAD")
    with pytest.raises(ValueError, match="non valido"):
        w2c._StdlibTwoPhaseCommitPrepare(
            transaction_id="tx1", target_path="t", staging_path="s", expected_sha256="a" * 64, crc32=1, timestamp_utc=float("nan"),
        )
    with pytest.raises(ValueError, match="timeout_ms"):
        w2c._StdlibTwoPhaseCommitPrepare(
            transaction_id="tx1", target_path="t", staging_path="s", expected_sha256="a" * 64, crc32=1, timestamp_utc=1.0, timeout_ms=True,  # type: ignore[arg-type]
        )

    monkeypatch.setitem(sys.modules, "schemas.nk_ipc_contracts", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "scripts.schemas.nk_ipc_contracts", None)  # type: ignore[arg-type]
    c1, c2, c3 = w2c._load_ipc_contract_classes()
    assert (c1, c2, c3) == (w2c._StdlibIPCPointerReturn, w2c._StdlibTwoPhaseCommitPrepare, w2c._StdlibTwoPhaseCommitVerdict)


@pytest.mark.fast
def test_g1_somega_v11_promoter_tier_b_edge_guards(tmp_path: Path) -> None:
    """[S-OMEGA v1.1] Copre rami residui promoter.py: checkpoint, PATCH_NOTES, TIER_C, outside repo."""
    from _internal.win32_2pc_engine import promoter as w2p

    repo = tmp_path / "prom_edge"
    stg = repo / ".staging"
    (repo / "nk_genome").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (stg / "nk_genome").mkdir(parents=True)
    (stg / ".agents").mkdir(parents=True)
    (repo / "checkpoint_1.json").write_text("{}", encoding="utf-8")
    (repo / "nk_genome" / "patch_notes.md").write_text("# P\n## `[1.0.0]` Init\n", encoding="utf-8")
    (stg / "nk_genome" / "patch_notes.md").write_text("# P\n", encoding="utf-8")
    (stg / ".agents" / "AGENTS.md").write_text("# A\n", encoding="utf-8")

    with pytest.raises(TwoPhaseCommitError, match="checkpoint"):
        w2p._assert_not_tier_b_forbidden_mutation("checkpoint_1.json", repo / "checkpoint_1.json", is_delete=False, stg_bytes=b"{}")
    with pytest.raises(TwoPhaseCommitError, match="cancellazione storico"):
        w2p._assert_not_tier_b_forbidden_mutation("nk_genome/patch_notes.md", repo / "nk_genome" / "patch_notes.md", is_delete=True)
    with pytest.raises(TwoPhaseCommitError, match="header storici"):
        w2p._collect_tier_b_payloads([stg / "nk_genome" / "patch_notes.md"], stg, repo, repo.resolve())
    with pytest.raises(TwoPhaseCommitError, match="TIER_C_PROMOTION_BLOCKED"):
        w2p._verify_broker_tier_b_attestation_strict(repo, stg, [stg / ".agents" / "AGENTS.md"], [], "reason ok", "v2-bound:abc", "a" * 64, "c1")
    with pytest.raises(TwoPhaseCommitError, match="Path traversal"):
        w2p._collect_tier_b_deletions(["../outside.py"], repo, repo.resolve())
    assert w2p._run_post_commit_consolidation(repo, bid="b1", post_consolidate=False, norm_lane=None, milestone=None, committed=[], deleted=[], stg_sha="a" * 64, bl_upd=None, exp_bl_sha=None, ct_key=None) == {}

    # Copertura rami token_broker helpers
    from _internal.nk_sovereign_mcp import token_broker as tb

    assert (tb._parse_broker_stdout("log"), tb._parse_broker_stdout("{bad"), tb._parse_broker_stdout("[1]"), tb._parse_broker_stdout('{"ok": 1}')) == ({}, {}, {}, {"ok": 1})
    assert tb._read_head_seq_if_present(repo) is None
    assert tb._maybe_consume_tier_b_quota(repo, "c1", {"eff_tier": "TIER_A"}, "b1", 0, None, None, None) == (None, False)
    assert tb._maybe_consume_tier_b_quota(repo, "c1", {"eff_tier": "TIER_B", "remaining_promotions": 2}, "b1", 1, 5, 5, None) == (2, False)
    assert tb._verify_tier_b_pre_promote(repo, "c1", "c1", "l1", "TIER_A", "a" * 64, None, None) is None
    k_tb = tmp_path / "k_tb_edge.key"
    k_tb.write_bytes(b"t" * 32)
    assert tb._verify_tier_b_pre_promote(repo, "c_missing", "c_missing", "l1", "TIER_B", "a" * 64, k_tb, k_tb)["status"] == "DENIED"


@pytest.mark.fast
def test_g1_c016_oracle_sibling_scope_and_refreeze(tmp_path: Path) -> None:
    """[C-016] Copre has_oracle_sibling_scope su repo esterno senza scripts/ vs hub e rifiuto chiavi ../ su refreeze."""
    from _internal.nk_common.oracle_lock import has_oracle_sibling_scope
    from _internal.nk_transcript_tools.oracle_and_grounding import handle_oracle_lock

    ext = tmp_path / "ext_no_scripts"
    for d in ("tests", "nk_genome", ".github/workflows", "nk_tracking", ".agents"):
        (ext / d).mkdir(parents=True)
    tf_e = ext / "tests" / "test_a.py"
    tf_e.write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ext / "nk_genome" / "MODULE_INDEX.md").write_text("# I\n", encoding="utf-8")
    (ext / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    assert (has_oracle_sibling_scope(ext), w2_lr._map_rel_to_lock_keys(ext, "nk_genome/MODULE_INDEX.md")) == (False, {})
    lp_e = ext / "nk_tracking" / "oracle_lock.json"
    res_ce, rc_ce = handle_oracle_lock("create", ext / "tests", lp_e)
    assert (rc_ce, res_ce["passed"], set(json.loads(lp_e.read_text(encoding="utf-8"))["files"])) == (0, True, {"test_a.py"})

    write_oracle_lock_manifest(lp_e, ext / "tests", {"test_a.py": compute_lf_sha256(tf_e), "../pytest.ini": compute_lf_sha256(ext / "pytest.ini")})
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY"):
        w2_lr._apply_single_lock_refreeze(ext, "oracle_lock.json", lp_e, ["tests/test_a.py"], [])

    hub = tmp_path / "hub_scripts"
    for d in ("tests", "scripts", "nk_genome", ".github/workflows", "nk_tracking"):
        (hub / d).mkdir(parents=True)
    (hub / "tests" / "test_h.py").write_text("def test_h():\n    assert True\n", encoding="utf-8")
    (hub / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    mi_h = hub / "nk_genome" / "MODULE_INDEX.md"
    mi_h.write_text("# H1\n", encoding="utf-8")
    assert (has_oracle_sibling_scope(hub), w2_lr._map_rel_to_lock_keys(hub, "nk_genome/MODULE_INDEX.md")) == (True, {"oracle_lock.json": "../nk_genome/MODULE_INDEX.md"})
    lp_h = hub / "nk_tracking" / "oracle_lock.json"
    handle_oracle_lock("create", hub / "tests", lp_h)
    mi_h.write_text("# H2\n", encoding="utf-8")
    upd = w2_lr.refreeze_impacted_locks_atomic(hub, ["nk_genome/MODULE_INDEX.md"], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert (upd, handle_oracle_lock("verify", hub / "tests", lp_h)[1]) == (["oracle_lock.json"], 0)


@pytest.mark.fast
def test_g1_subwave1_promoter_broker_and_tier_ast_closure(tmp_path: Path) -> None:
    """[S-OMEGA] Copre rami scoperti di promoter_broker_helpers.py e tier_ast_closure.py."""
    import ast
    from _internal.win32_2pc_engine import promoter_broker_helpers as pbh, tier_ast_closure as tac

    repo = tmp_path / "pb_tac"
    stg = repo / ".staging"
    (stg / "docs").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    dm = stg / ".deleted_files.json"
    assert pbh._is_broker_tier_a_only_batch(repo, stg, [], dm) is False
    doc_f = stg / "docs" / "a.md"
    doc_f.write_text("# A\n", encoding="utf-8")
    assert pbh._is_broker_tier_a_only_batch(repo, stg, [doc_f], dm) is True
    dm.write_text("{bad", encoding="utf-8")
    assert pbh._is_broker_tier_a_only_batch(repo, stg, [doc_f], dm) is False
    with pytest.raises(TwoPhaseCommitError):
        pbh._prepare_batch_payloads_and_deletions(repo, repo.resolve(), stg, [doc_f], dm, attested_tier_b=True, allow_governance_override=False, governance_override_reason="reason ok", overridden_paths=[], governance_token="v2-bound:x", stg_manifest_sha="a" * 64, broker_conv_id="c1")

    assert pbh._assert_no_reparse_in_rel_chain(repo, "docs/a.md") == (repo / "docs" / "a.md")
    c_rp = ast.parse("runpy.run_path('scripts/x.py')").body[0].value  # type: ignore[attr-defined]
    c_sp = ast.parse("importlib.util.spec_from_file_location('pkg.m', 'scripts/m.py')").body[0].value  # type: ignore[attr-defined]
    assert (tac._extract_dynamic_file_paths(c_rp), tac._extract_dynamic_file_paths(c_sp), tac._extract_dynamic_import(c_sp)) == (["scripts/x.py"], ["scripts/m.py"], "pkg.m")
    assert (tac._build_safe_path_cands("scripts/a.py", "C:/x.py"), tac._build_safe_path_cands("scripts/a.py", "../esc.py")) == ([], [])
    assert tac._stats_still_match(((str(tmp_path / "missing.py"), 1, 1),)) is False
    (repo / "scripts" / "nk_hook_gate.py").write_text("import bad_syn\n", encoding="utf-8")
    (stg / "scripts" / "bad_syn.py").write_text("def x(:\n", encoding="utf-8")
    cl1, syn1 = tac.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    cl2, syn2 = tac.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    assert (cl1 == cl2, "scripts/bad_syn.py" in syn1, syn1 == syn2) == (True, True, True)


@pytest.mark.fast
def test_g1_subwave1_handlers_schema_branches(tmp_path: Path) -> None:
    """[C-074][S-OMEGA] Copre rami scoperti di nk_sovereign_mcp/handlers_schema.py."""
    from _internal.nk_sovereign_mcp import handlers_schema as hs

    assert hs._validate_targets_no_dash(None) is None
    assert hs._validate_targets_no_dash("bad") == "invalid_targets_type"
    assert "invalid_target" in str(hs._validate_targets_no_dash(["-v"]))
    assert hs._validate_pytest_args("   ") is None
    assert "invalid_pytest_args" in str(hs._validate_pytest_args('"unclosed'))
    assert hs._validate_pytest_args("-q --tb=short -m fast --maxfail=1") is None
    assert "disallowed_pytest_arg" in str(hs._validate_pytest_args("--evil=1"))
    assert "disallowed_grid_tier" in str(hs._validate_verify_args("pytest_isolated", {"grid_tier": "T9"}))
    assert "disallowed_profile" in str(hs._validate_verify_args("dast_sandbox", {"profile": "rogue"}))
    assert hs._validate_verify_args("ast_guard", {"targets": ["scripts/a.py"]}) is None

    c_ast = hs._cmd_ast_guard({"targets": ["a.py"], "allowed_files": ["a.py", "b.py"]}, tmp_path, "la")
    c_py = hs._cmd_pytest_isolated({"targets": ["tests/t.py"], "use_evidence_cache": True, "full_grid": True, "grid_tier": "T1"}, tmp_path, "la")
    c_dast = hs._cmd_dast_sandbox({"verify_holdout": True, "timeout_sec": 30}, tmp_path, "la")
    c_rsi = hs._cmd_rsi_convergence({"vibe_check": True, "profile": "code_rsi"}, tmp_path, "la")
    assert ("--allowed-files" in c_ast, "--use-evidence-cache" in c_py, "--full-grid" in c_py) == (True, True, True)
    assert ("--verify-holdout" in c_dast, "--vibe-check" in c_rsi) == (True, True)


@pytest.mark.fast
def test_g1_subwave1_handlers_exec_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-074][S-OMEGA] Copre rami scoperti di nk_sovereign_mcp/handlers_exec.py."""
    from _internal.nk_common import report_signing as rs
    from _internal.nk_sovereign_mcp import handlers_exec as he

    assert he._bound_text("x" * (he._MAX_STREAM_CHARS + 5)).endswith("...[TRUNCATED]")
    assert (he._parse_stdout_json(""), he._parse_stdout_json("not json"), he._parse_stdout_json('noise\n{"k": 2}')) == (None, None, {"k": 2})
    assert (he._normalize_status_and_tier("REQUIRES_HUMAN_TIER_C", "bad"), he._normalize_status_and_tier("BAD", "TIER_B")) == (("BLOCKED", "TIER_A"), ("ERROR", "TIER_B"))
    assert he._extract_ledger_seq_hash({"seq": 0, "record_hash": ""}, {}) == (0, "", False)
    assert he._extract_ledger_seq_hash({"seq": 3, "record_hash": "abc"}, {}) == (3, "abc", True)

    monkeypatch.setattr(he, "append_ledger_entry", lambda *_a, **_k: _raise_exc(OSError, "disk full"))
    det_e: Dict[str, Any] = {}
    assert he._apply_receipt_ledger(tmp_path, "c1", "t", "l", 0, "", "OK", "TIER_A", "ok", det_e)[2:] == ("ERROR", 1, "ledger_append_failed:disk full")
    assert "ledger_error" in det_e

    k_rep = tmp_path / "rep_he.key"
    rs.ensure_report_signing_hmac_key(k_rep)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(k_rep))
    monkeypatch.setattr(he, "append_ledger_entry", lambda *_a, **_k: {"seq": 4, "record_hash": "rh4"})
    r_tc = he.adapt_broker_receipt(tmp_path, {"status": "REQUIRES_HUMAN_TIER_C", "staging_manifest_sha256": "a" * 64}, conv_id="c1", lane_id="l1")
    r_ok = he.adapt_broker_receipt(tmp_path, {"status": "OK", "ledger_seq": 7, "ledger_record_hash": "rh7", "details": {"dry_run": True}}, conv_id="c1")
    assert (r_tc["status"], r_tc["tier"], r_tc["exit_code"], r_ok["ledger_seq"], r_ok["details"]["action"]) == ("BLOCKED", "TIER_C", 2, 7, "dry_run")


@pytest.mark.fast
def test_g1_subwave1_broker_proofs_branches(tmp_path: Path) -> None:
    """[C-073][S-OMEGA] Copre rami scoperti di nk_sovereign_mcp/broker_proofs.py."""
    from _internal.nk_sovereign_mcp import broker_proofs as bp

    assert [bp._norm_rel_scope_str("../bad"), bp._norm_rel_scope_str("/abs"), bp._norm_rel_scope_str("./a//b/")] == [("", False), ("", False), ("a/b/", True)]
    assert bp._scope_covers_all_paths(["tests/"], ["tests/a.py"]) is None
    assert bp._scope_covers_all_paths(["tests/"], ["scripts/a.py"]) is not None
    assert bp._load_report_obj({"x": 1}, "dast")[0] == {"x": 1}
    no_ho = {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "evaluator"}
    assert bp._has_dast_holdout_or_evaluator({"profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}) is True
    assert bp._has_dast_holdout_or_evaluator(no_ho) is False and bp._is_dast_holdout_bad(no_ho) is True
    assert "profile=='evaluator' e holdout_verification" in str(bp._validate_dast_claims(no_ho))
    assert bp._has_code_files(["a.md"]) is False
    assert bp._check_rsi_certification_fields({"certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, False) is None
    assert "mancante" in str(bp._verify_rsi_proof(tmp_path, "a" * 64, None, None))
    assert bp._verify_lane_ownership_if_needed(tmp_path, "l_unreg", "c1") is None
    assert bp._verify_baseline_and_gov_lock(tmp_path, tmp_path / ".staging") is None


@pytest.mark.fast
def test_c014_c020_commit_train_orchestrator_outcomes_and_rebase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014][C-020] Copre orchestrator outcomes, _resolve_effective_base_seq, REGATE_FAILED e MAX_REBASES_EXCEEDED."""
    fail_o = w2_cto._fail_outcome("REGATE_FAILED", "l1", "err", rebases=1, barrier=True)
    assert (fail_o.passed, fail_o.priority_barrier_used) == (False, True)
    ok_o = w2_cto._build_success_outcome("l1", {"batch_id": "b1", "committed_seq": 3, "committed_files": [{"relative_path": "a.py"}]}, 0, False)
    assert (ok_o.passed, ok_o.committed_seq) == (True, 3)
    with pytest.raises(ValueError, match="base_seq"):
        w2_cto._resolve_effective_base_seq(tmp_path, "l1", True, key_path=None)
    assert w2_cto._resolve_effective_base_seq(tmp_path, "l1", 7, key_path=None) == 7
    assert w2_cto._resolve_effective_base_seq(tmp_path, "l1", -1, key_path=None) == 0
    assert w2_cto.run_commit_train_promote(tmp_path, lane_id="").status == "INVALID_LANE"

    root = tmp_path / "ws_cto"
    (root / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (root / ".staging" / "lanes" / "l1" / "a.txt").write_text("hi", encoding="utf-8")
    assert w2_cto.run_commit_train_promote(root, lane_id="l1", base_seq=0, run_gates_fn=lambda _m, _s: {"passed": False, "violations": ["bad"]}).status == "REGATE_FAILED"

    monkeypatch.setattr(w2_cto, "_execute_l1_cas_promote", lambda *_a, **_k: (True, None))
    res_reb = w2_cto.run_commit_train_promote(root, lane_id="l1", base_seq=0, max_rebases=1, run_gates_fn=lambda m_d, s: {"passed": bool(w2_dr._audit_scripts_tree(m_d).get("passed", False)), "validated_seq": s, "violations": []})
    assert (res_reb.status, res_reb.rebase_attempts) == ("MAX_REBASES_EXCEEDED", 2)


@pytest.mark.fast
def test_c015_sublane_consolidator_explicit_disjoint_verify_and_promote(tmp_path: Path) -> None:
    """[C-015] Copre sublane explicit errors, _collect_sublane_changes, delete-vs-write conflict, materialize_parent_verified e status."""
    lanes_d = tmp_path / ".staging" / "lanes"
    (lanes_d / "f2_sub1" / "scripts").mkdir(parents=True)
    (lanes_d / "f2_sub1" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (lanes_d / "f2_sub1" / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    with pytest.raises(ValueError, match="non e sub-lane"):
        w2_sub._resolve_explicit_sublanes(tmp_path, "f2", ["other_lane"])
    writes, deletes = w2_sub._collect_sublane_changes(tmp_path, "f2_sub1", lanes_d / "f2_sub1")
    assert ("scripts/a.py" in writes, deletes) == (True, ["scripts/old.py"])

    s1, s2 = tmp_path / "s1", tmp_path / "s2"
    s1.mkdir()
    s2.mkdir()
    (s1 / "a.json").write_text('{"x": 1}', encoding="utf-8")
    (s2 / "a.json").write_text("{}", encoding="utf-8")
    (s1 / ".deleted_files.json").write_text('["b.json"]', encoding="utf-8")
    (s2 / "b.json").write_text('{"y": 2}', encoding="utf-8")
    assert len(w2_sub._detect_and_collect_disjoint_merge(tmp_path, [("s1", s1), ("s2", s2)])[2]) == 2

    root = tmp_path / "ws_snap"
    p_stg, tmp_m = root / ".staging" / "lanes" / "f2", tmp_path / "tmp_m"
    (p_stg / "scripts").mkdir(parents=True)
    (tmp_m / "scripts").mkdir(parents=True)
    pf = p_stg / "scripts" / "keep.py"
    pf.write_bytes(b"KEEP = 1\n")
    sub_f = tmp_path / "sub_new.py"
    sub_f.write_bytes(b"NEW = 2\n")
    (tmp_m / "scripts" / "new.py").write_bytes(b"NEW = 2\n")
    mf = {"scripts/keep.py": ("f2", pf), "scripts/new.py": ("f2_a", sub_f)}
    hashes = {"scripts/keep.py": hashlib.sha256(b"KEEP = 1\n").hexdigest(), "scripts/new.py": hashlib.sha256(b"NEW = 2\n").hexdigest()}
    w2_sub._materialize_parent_verified(root, p_stg, "f2", tmp_m, mf, ["old.py"], hashes)
    assert ((p_stg / "scripts" / "new.py").is_file(), (p_stg / ".deleted_files.json").is_file(), w2_sub._resolve_merge_base_seq(root, "f2", ["f2_a"], 4)) == (True, True, 4)

    root_con = tmp_path / "ws_con"
    (root_con / ".staging" / "lanes" / "f2_a").mkdir(parents=True)
    assert w2_sub.consolidate_sublanes_and_promote(root_con, "missing_p")["status"] == "NO_SUBLANES_FOUND"
    (root_con / ".staging" / "lanes" / "f2_a" / "uniq.py").write_text("Y = 2\n", encoding="utf-8")
    assert w2_sub.consolidate_sublanes_and_promote(root_con, "f2", run_combined_gate_fn=lambda _d, _l: {"passed": False})["status"] == "COMBINED_GATE_FAILED"
    w2_sub._cleanup_after_promote(root_con, "f2", [("f2_a", root_con / ".staging" / "lanes" / "f2_a")], True, True)
    assert not (root_con / ".staging" / "lanes" / "f2_a").exists()


@pytest.mark.fast
def test_c019_oracle_bridge_helpers_snapshot_and_v1_projection(tmp_path: Path) -> None:
    """[C-019] Copre _safe_int/_safe_duration_s/_derive_repo_counts, snapshot_from_oracle_result e append_v1_telemetry_projection."""
    assert (tr_ob._safe_int(True, 5), tr_ob._safe_int("bad", 3)) == (5, 3)
    assert (math.isnan(tr_ob._safe_duration_s(-1.0)), tr_ob._safe_duration_s(None)) == (True, 0.0)
    assert tr_ob._resolve_tier({"certification_tier": "INVALID"}) == "UNMEASURED"
    assert tr_ob._resolve_raw_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.5}) == 88.5
    assert tr_ob._resolve_global_branch_cov({"true_branch_coverage_pct": 88.5}, {}) == 0.885

    ws = tmp_path / "ws_ob"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("def f():\n    assert True\n", encoding="utf-8")
    (ws / ".staging" / "doc.md").write_text("Vedi [link](a.md).\n", encoding="utf-8")
    assert tr_ob._derive_repo_counts(ws) == (1, 1, 2)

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
    assert (snap.g_hard, snap.f_holdout >= 3, snap.contract_violations >= 2, snap.twin_parity_ok) == (0, True, True, 0)
    cell = tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT")
    tkt = tr_sh._next_ticket(None, session_id="sess_ob_1", step_seq=1, iteration=0, phase="DECIDE", cell=cell, baseline_sha="0" * 64, prev_tkt_sha="0" * 64)
    pareto = tr_par.evaluate_pareto_decision(_mk_snap(), _mk_snap(q_v2=95.0), "IMPROVEMENT", workspace_root=tmp_path)
    tr_ob.append_v1_telemetry_projection(tmp_path, snap, tkt, cell, pareto)
    assert (tmp_path / "nk_tracking" / "rsi_telemetry.jsonl").is_file()


@pytest.mark.fast
def test_g1_wave3_tier_classifier_and_constants_parity(tmp_path: Path) -> None:
    """[Wave3] Copre nk_genome/PATCH_NOTES.md & nk_docs_and_setup/ TIER_A, nk_genome/configs/ TIER_C e constants parity."""
    import ast
    from _internal.nk_common import shared_helpers as sh
    from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
    from _internal.win32_2pc_engine import constants as w2c, tier_classifier as tc

    repo = tmp_path / "repo_w3"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    res_a = tc.classify_staging_tier(repo, ["nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/install.sh"])
    res_c = tc.classify_staging_tier(repo, ["nk_genome/configs/saturation_thresholds.json"])
    assert (res_a["effective_tier"], res_a["tier_a_paths"]) == ("TIER_A", ["nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/install.sh"])
    assert (res_c["effective_tier"], res_c["requires_human_approval"], res_c["broker_eligible"]) == ("TIER_C", True, False)
    assert w2c._COMMON_GOV_PREFIXES == tc.TIER_C_PREFIXES
    assert set(tc.VERIFIER_ENTRYPOINTS).issubset(w2c._COMMON_GOV_DENYLIST)
    assert w2c.is_protected_governance_path("nk_genome/configs/saturation_thresholds.json", repo_root=repo) is True
    assert w2c.is_protected_governance_path("nk_genome/PATCH_NOTES.md", repo_root=repo) is False
    assert w2_lr._normalize_rel("./scripts/a.py") == "scripts/a.py"
    assert w2_lr._map_rel_to_lock_keys(repo, "C:bad.py") == {}
    assert w2_lr._map_rel_to_lock_keys(repo, "pytest.ini") == {"oracle_lock.json": "../pytest.ini"}
    assert w2_lr._map_rel_to_lock_keys(repo, ".agents/x.md") == {"oracle_lock.json": "../.agents/x.md"}
    outer = tmp_path / "outer_ws"
    for sub in ("NK_Hub", "scripts", "tests"):
        (outer / sub).mkdir(parents=True)
    assert w2_lr._map_rel_to_lock_keys(outer, ".agents/x.md") == {}
    ext_only = tmp_path / "ext_only"
    (ext_only / "tests").mkdir(parents=True)
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY"):
        w2_lr._assert_no_forbidden_sibling_keys(ext_only, "oracle_lock.json", {"../scripts/a.py": "abc"})
    assert w2_lr._map_rel_to_lock_keys(repo, "nk_genome/configs/saturation_thresholds.json") == {"oracle_lock.json": "../nk_genome/configs/saturation_thresholds.json"}
    assert w2_lr._map_rel_to_lock_keys(repo, "nk_genome/modules/DOM-01.md") == {"oracle_lock.json": "../nk_genome/modules/DOM-01.md"}
    assert w2_lr._map_rel_to_lock_keys(repo, "nk_genome/other/sub.md") == {}
    assert w2_lr._map_rel_to_lock_keys(repo, "nk_tracking/benchmark_suite/b.json") == {"oracle_lock.json": "../nk_tracking/benchmark_suite/b.json"}
    assert w2_lr._map_rel_to_lock_keys(repo, ".github/README.md") == {"oracle_lock.json": "../.github/README.md"}
    assert w2_lr._map_rel_to_lock_keys(repo, "../escape.py") == {}
    fmap = {"../scripts/gone.py": "deadbeef"}
    w2_lr._apply_committed_rel_to_map(repo.resolve(), "oracle_lock.json", "nk_docs_and_setup/README.md", fmap)
    w2_lr._apply_committed_rel_to_map(repo.resolve(), "oracle_lock.json", "scripts/gone.py", fmap)
    assert "../scripts/gone.py" not in fmap
    (repo / "tests" / "t.py").write_text("x=1\n", encoding="utf-8")
    (repo / "tests" / "keep.py").write_text("y=2\n", encoding="utf-8")
    ol_path = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(ol_path, repo / "tests", {"t.py": compute_lf_sha256(repo / "tests" / "t.py"), "keep.py": compute_lf_sha256(repo / "tests" / "keep.py")})
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_INVALID"):
        w2_lr.refreeze_impacted_locks_atomic(repo, ["tests/t.py"], [], pre_lock_valid=False, has_valid_gov_token=True)
    w2_lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", ol_path, [], ["tests/t.py", "nk_docs_and_setup/README.md"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_lr, "write_oracle_lock_manifest", lambda *a, **k: {"passed": False, "error": "disk"})
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FAILED"):
            w2_lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", ol_path, [], [])
        mp.setattr(w2_lr, "is_reparse_entry", lambda p: p == repo.resolve())
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            w2_lr._assert_no_reparse_rel_chain(repo.resolve(), "tests/t.py")
        mp.setattr(w2_lr, "is_reparse_entry", lambda p: p.name == "t.py")
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            w2_lr._assert_no_reparse_rel_chain(repo.resolve(), "tests/t.py")
        mp.setattr(w2_lr, "is_reparse_entry", lambda p: p.name == "oracle_lock.json")
        with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_REPARSE"):
            w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/t.py"])
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            w2_lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", ol_path, [], [])
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_INVALID"):
        w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/t.py"])
    with pytest.raises(TwoPhaseCommitError, match="Lock non supportato"):
        w2_lr._lock_target_dir(repo, "bad.json")
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.assert_refreeze_authorized(repo, ["nk_genome/configs/saturation_thresholds.json"], has_valid_gov_token=False, attested_tier_b=True)
    assert w2_lr.refreeze_impacted_locks_atomic(repo, ["nk_docs_and_setup/README.md"], [], pre_lock_valid=True, has_valid_gov_token=False) == []
    assert sh.unpack_shard_intent_table(None) == {}
    assert sh.unpack_shard_intent_table({"_routes": "not_list", "k": 1}) == {"k": 1}
    assert sh.unpack_shard_intent_table({"_routes": [["DOM-01", "SK", ["k1"]], "bad"], "k2": ["DOM-02", "SK2"]}) == {"k1": ["DOM-01", "SK"], "k2": ["DOM-02", "SK2"]}
    mod = ast.parse("@property\ndef a(): pass\n@a.setter\ndef b(): pass\n@x.unknown\ndef d(): pass\n")
    assert [sh.classify_decorator_role(n) for n in mod.body] == ["property", "setter", ""]
    assert sh.is_valid_finite_score(True) is None and sh.is_valid_finite_score(float("inf")) is None and sh.is_valid_finite_score("str") is None and sh.is_valid_finite_score(1.5) == 1.5
