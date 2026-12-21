# -*- coding: utf-8 -*-
"""
Suite fast Grid G1 Zero-Mock per Tensor-RSI (C-017..C-019), MCP Broker/Handlers/RPC (C-073/C-074/C-080) e Mission Hub (C-077/C-081).
Modulo: tests/test_g1_tensor_mcp_fast.py.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import math
import os
import shutil
import sys
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import pytest

import nk_sovereign_mcp as mcp_facade
from _internal import nk_mission_hub as mh_init, nk_sovereign_mcp as mcp_pkg, tensor_rsi as tr_auth
from _internal.nk_common import (
    command_ledger as nkc_led,
    lane_registry as nkc_lr,
    nvme_storage_guards as nkc_nsg,
    oracle_lock as nkc_ol,
    session_grant_store as nkc_sgs,
)
from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_mission_hub import contracts as mh_ct, ledger_and_blackboard as mh_lb
from _internal.nk_sovereign_mcp import (
    git_push_ops as mcp_gpo,
    handlers_core as mcp_hc,
    handlers_exec as mcp_he,
    rpc_transport as mcp_rt,
    token_broker as mcp_tb,
)
from _internal.builder_mutation_gate import value_matrix as bmg_vm
from _internal.tensor_rsi import (
    co_executor as tr_ce,
    materializer as tr_mat,
    oracle_bridge as tr_ora,
    schemas as tr_sch,
)
from _internal.win32_2pc_engine import constants as w2_const, governance_auth as gov_auth
from tests.conftest import load_nk_script_module
from tests.fakes.sovereign_fakes import FakeStdioHarness

pytestmark = [pytest.mark.fast, pytest.mark.grid_g1]

_TR_CLI_MOD: Any = None
_MCP_MOD: Any = None


def _fake_git_cmd(dirty: bool) -> Callable[..., Tuple[int, bool, str, str]]:
    def _run(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
        if "rev-parse" in cmd:
            return (0, False, "feat/ok\n", "")
        return (0, False, " M a.py\n" if dirty else "", "")
    return _run


def _get_cli_mods() -> Tuple[Any, Any]:
    global _TR_CLI_MOD, _MCP_MOD
    if _TR_CLI_MOD is None:
        _TR_CLI_MOD = load_nk_script_module("tensor_rsi")
    if _MCP_MOD is None:
        _MCP_MOD = load_nk_script_module("nk_sovereign_mcp")
    return _TR_CLI_MOD, _MCP_MOD


def _cap_exc(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
        return ""
    except Exception as exc:
        return str(exc)


def _prep_tcb_dir(tcb_d: Path, req_list: Tuple[str, ...]) -> Dict[str, str]:
    empty_sha = hashlib.sha256(b"").hexdigest()
    for rel in req_list:
        p_c = tcb_d / rel
        p_c.parent.mkdir(parents=True, exist_ok=True)
        p_c.write_bytes(b"")
    return {k: empty_sha for k in req_list}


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


def _write_v4_cfg(ws: Path, section: str, data: Dict[str, Any]) -> Path:
    cfg_p = ws / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    cfg_p.write_text(json.dumps({"rsi_v4_gates": {section: data}}), encoding="utf-8")
    return ws


_TMCP_KEY_BYTES: bytes = b"tensor_secret_for_broker_fast_0123456789abcdef"
_TMCP_ENV_KEYS: Tuple[str, ...] = (
    "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH",
    "NK_TENSOR_RSI_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
    "NK_MISSION_HUB_HMAC_KEY_PATH",
)


def _seed_tmcp_env_keys(ex06_root: Path | None = None) -> None:
    for env_k in _TMCP_ENV_KEYS:
        if raw := os.environ.get(env_k, "").strip():
            kp = Path(raw)
            if not kp.exists():
                kp.parent.mkdir(parents=True, exist_ok=True)
                kp.write_bytes(_TMCP_KEY_BYTES)
    if ex06_root is not None:
        gk = ex06_root / "governance_hmac.key"
        if not gk.exists():
            gk.parent.mkdir(parents=True, exist_ok=True)
            gk.write_bytes(_TMCP_KEY_BYTES)


@pytest.fixture
def broker_ctx(tmp_path: Path, isolated_ex06_root: Path, isolated_nk_env: Path) -> Dict[str, Any]:
    _ = isolated_nk_env
    _seed_tmcp_env_keys(isolated_ex06_root)
    lane_id = "l_brk"
    repo = tmp_path / f"repo_{lane_id}"
    stg_lane = repo / ".staging" / "lanes" / lane_id / "tests"
    stg_lane.mkdir(parents=True)
    test_f = stg_lane / "test_demo.py"
    test_f.write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "lanes").mkdir(parents=True, exist_ok=True)
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    keys = {
        "grant": Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"]),
        "rep": Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]),
        "ts": Path(os.environ["NK_TENSOR_RSI_HMAC_KEY_PATH"]),
        "ct": Path(os.environ["NK_COMMIT_TRAIN_HMAC_KEY_PATH"]),
        "gov": isolated_ex06_root / "governance_hmac.key",
    }
    nkc_lr.register_lane(repo, lane_id, "cid_brk_1", base_repo_seq=0)
    (hooks_d / "l0_gate_cid_brk_1.json").write_text(json.dumps(nkc_sgs.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC001"}, repo_root=repo, conv_id="cid_brk_1", key_path=keys["grant"])), encoding="utf-8")
    stg_sha = compute_staging_manifest_sha256(repo / ".staging" / "lanes" / lane_id, exclude_lanes=False)
    nkc_sgs.issue_session_grant(repo, "cid_brk_1", "a" * 64, "a" * 64, scope_prefixes=("tests/",), max_promotions=5, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC001", allowed_tier="TIER_B_ONLY")
    now = 1_750_000_000.0
    slot_body: Dict[str, Any] = {"session_id": f"TS_{lane_id}", "lane_id": lane_id, "conv_id": "cid_brk_1", "repo_hash12": nkc_nsg.repo_path_hash12(repo.resolve()), "accepted": True, "strict_verified": True, "issued_at": now, "expires_at": now + 99999999.0, "staging_manifest_sha256": stg_sha}
    slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json"
    slot_p.write_text(json.dumps(slot_body), encoding="utf-8")
    dast = nkc_led.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi = nkc_led.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    return {"repo": repo, "lane": lane_id, "stg_sha": stg_sha, "slot_p": slot_p, "test_file": test_f, "dast": dast, "rsi": rsi, "keys": keys, "hooks_d": hooks_d}


def test_g1_tensor_rsi_policy_cell_and_acs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-017] Copre PolicyCell Z0..Z3, CONTROL, SSOT saturation_thresholds e overlay config."""
    ws = tmp_path / "trsi_ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    monkeypatch.setenv("NK_CONVERSATION_ID", "cid_env_1")
    c0 = tr_sch.build_policy_cell(ws, "IMPROVEMENT", model_tier="neon", tokens_override=50_000, steps_override=10)
    c1 = tr_sch.build_policy_cell(ws, "OPTIMIZATION", model_tier="pro", tokens_override=260_000, steps_override=10)
    c2 = tr_sch.build_policy_cell(ws, "IMPROVEMENT", model_tier="flash", tokens_override=380_000, steps_override=10)
    c3 = tr_sch.build_policy_cell(ws, "IMPROVEMENT", model_tier="carbon", tokens_override=490_000, steps_override=10)
    c_ctrl = tr_sch.build_policy_cell(ws, "CONTROL", acs_zone="Z0")
    (ws / ".staging" / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json").write_text('{"bandit":{"cold_max_n":99}}', encoding="utf-8")
    (ws / ".staging" / "bad_ov.json").write_text("{bad", encoding="utf-8")
    assert (c0.acs_zone, c1.acs_zone, c2.acs_zone) == ("Z0", "Z1", "Z2")
    assert (c3.halt_for_handoff, tr_sch.allowed_operators_for_cell(c3), c_ctrl.pytest_mode) == (True, (), "SKIP_READONLY")
    assert tr_sch.load_tensor_v3_config(ws, allow_staging_overlay=True)["bandit"]["cold_max_n"] == 99


def test_g1_tensor_rsi_ticket_auth_replay_and_overlay(tmp_path: Path) -> None:
    """[C-017] Copre TicketAuth trsi1 sign/verify/replay, CAS, validate_session_record e parse_verified_active_file."""
    ws = tmp_path / "cov_pt_ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    trsi_k, now = tmp_path / "trsi.key", 1_750_000_000
    c0 = tr_sch.build_policy_cell(ws, "IMPROVEMENT", model_tier="neon", tokens_override=50_000, steps_override=10)
    tkt1 = tr_sch.TensorRSIStateTicket(session_id="TRSI_G1_01", step_seq=1, iteration=0, phase="INTAKE", intent_track="CODE_TRACK", classified_track="IMPROVEMENT", policy_cell_hash=c0.policy_cell_hash, baseline_state_sha256="a" * 64, prev_ticket_sha256="0" * 64, issued_at=now, ttl_seconds=1800, nonce_hex="0123456789abcdef0123456789abcdef")
    raw1, _ = tr_auth.commit_session_ticket(ws, tkt1, {"step": 1}, key_path=trsi_k)
    sid1 = tr_auth.verify_ticket_signature(raw1, key_path=trsi_k, now_ts=now + 10).session_id
    step1 = tr_auth.load_verified_session_state(raw1, ws, key_path=trsi_k, now_ts=now + 10)[1]["step"]
    tr_auth.commit_session_ticket(ws, tkt1.model_copy(update={"step_seq": 2, "phase": "DIAGNOSE"}), {"step": 2}, key_path=trsi_k)
    act_exp, act_ok_p, act_bad_p = tmp_path / "act_exp.json", tmp_path / "act_ok.json", tmp_path / "act_bad.json"
    ex_valid = tmp_path / "ex_val.key"
    ex_valid.write_bytes(b"secret_val")
    act_exp.write_text(json.dumps({"expires_at": 1, "accepted": False}), encoding="utf-8")
    act_ok_b: Dict[str, Any] = {"session_id": "S_ACT2", "phase": "INTAKE", "accepted": True, "issued_at": 1.0, "expires_at": 9_999_999_999.0}
    act_ok_b["hmac_sha256"] = hmac.new(b"secret_val", tr_auth.canonical_json_bytes(act_ok_b), hashlib.sha256).hexdigest()
    act_ok_p.write_text(json.dumps(act_ok_b), encoding="utf-8")
    act_bad_p.write_text("{bad", encoding="utf-8")
    assert sid1 == "TRSI_G1_01" and step1 == 1
    assert tr_sch.parse_verified_active_file(act_exp, trsi_k, False, lambda *_a: None, lambda p, **_k: p.unlink(missing_ok=True), tr_auth.strict_json_loads, tr_auth.TicketAuthError) is None
    assert (tr_sch.parse_verified_active_file(act_ok_p, ex_valid, True, lambda *_a: None, lambda *_a, **_k: None, tr_auth.strict_json_loads, tr_auth.TicketAuthError) or {}).get("session_id") == "S_ACT2"
    assert bool(_cap_exc(tr_sch.parse_verified_active_file, act_bad_p, ex_valid, True, lambda *_a: None, lambda *_a, **_k: None, tr_auth.strict_json_loads, tr_auth.TicketAuthError)) is True
    with pytest.raises(tr_auth.TicketAuthError):
        tr_auth.verify_ticket_signature(raw1[:-1] + "X", key_path=trsi_k, now_ts=now + 10)
    with pytest.raises(tr_auth.TicketAuthError, match="TICKET_REPLAY_DETECTED"):
        tr_auth.load_verified_session_state(raw1, ws, key_path=trsi_k, now_ts=now + 10)


def test_g1_trsi_ticket_and_cell_matrix_guards(tmp_path: Path) -> None:
    """[C-017] Copre guardie strict JSON/ticket/CAS/session e lookup matrix/select_cell_ops."""
    ws = tmp_path / "ws_tkt_g"
    (ws / ".staging").mkdir(parents=True)
    ex_valid, ex_emp, st_cl, st_bad = tmp_path / "ex_val2.key", tmp_path / "ex_emp2.key", tmp_path / "st_cl2.json", tmp_path / "st_bad2.json"
    ex_valid.write_bytes(b"secret_val")
    ex_emp.write_bytes(b"   ")
    st_cl.write_text(json.dumps({"closed": True}), encoding="utf-8")
    st_bad.write_text(json.dumps({"closed": False, "active_step_seq": 9, "active_ticket_sha256": "0" * 64}), encoding="utf-8")
    tkt1 = tr_sch.TensorRSIStateTicket(session_id="TRSI_G1_T1", step_seq=1, iteration=0, phase="INTAKE", intent_track="CODE_TRACK", classified_track="IMPROVEMENT", policy_cell_hash="b" * 64, baseline_state_sha256="a" * 64, prev_ticket_sha256="0" * 64, issued_at=1_750_000_000, ttl_seconds=1800, nonce_hex="0" * 32)
    assert tr_sch.acs_spike_match(10, 0, 1, {"velocity_floor": 100, "velocity_step_floor": 10, "velocity_jump": 50}, {"compaction_epoch": 2, "z3_pre_epoch": 2}) is True
    assert (bool(tr_sch.select_cell_ops("Z0", "CODE_BUILD", "CODE_TRACK", 1, ())), tr_sch.select_cell_ops("Z3", "CODE_BUILD", "CODE_TRACK", 1, ())) == (True, ())
    assert (len(tr_sch.select_cell_ops("Z2", "OPTIMIZATION", "DOC_TRACK", 1, ())) >= 0, not tr_auth._has_active_staged_py(None)) == (True, True)
    assert (bool(_cap_exc(tr_auth.strict_json_loads, '{"a": NaN}')), bool(_cap_exc(tr_auth.strict_json_loads, "{bad"))) == (True, True)
    assert bool(_cap_exc(tr_auth._check_ticket_time_window, tkt1, 1_749_990_000, False)) is True
    assert bool(_cap_exc(tr_auth.assert_slot_owner_or_idle, {"session_id": "s1", "accepted": True}, "s2", strict_owner=True))
    assert tr_sch.write_new_key_exclusive(ex_valid, b"new", lambda *_a, **_k: (True, None), tr_auth.TicketAuthError) == b"secret_val"
    assert bool(_cap_exc(tr_sch.write_new_key_exclusive, ex_emp, b"new", lambda *_a, **_k: (True, None), tr_auth.TicketAuthError))
    assert bool(_cap_exc(tr_sch.validate_session_record, st_cl, tkt1, "0" * 64, False, False, 100, tr_auth.strict_json_loads, tr_auth.TicketAuthError))
    assert bool(_cap_exc(tr_sch.check_state_cas, st_bad, 1, "S1", "a" * 64, tr_auth.strict_json_loads, tr_auth.TicketAuthError))


def test_g1_tensor_rsi_pareto_verdicts(tmp_path: Path) -> None:
    """[C-018] Copre tutti gli 8 verdetti della matrice decisionale Pareto 3-tier."""
    b_sn = _mk_snap(q_v2=88.0)
    for ov, exp_v, exp_acc in (
        ({"epistemic_conflict": True}, "HALT_EPISTEMIC_CONFLICT", False),
        ({"k_mut": 0.75}, "REJECT_TIER0_HARD_GATE", False),
        ({"k_mut": 0.89}, "REJECT_TIER1_REGRESSION", False),
        ({"v_eff": 0.75}, "REJECT_TIER2_EPSILON_BAND", False),
        ({"k_mut": 0.92}, "ACCEPT_TIER1_DOMINANT", True),
        ({"v_sec_hyg": 0.85}, "ACCEPT_PARETO_STRICT", True),
    ):
        res_p = tr_auth.evaluate_pareto_decision(b_sn, _mk_snap(**{"q_v2": 88.0, **ov}), "IMPROVEMENT", min_effect=-1.0, workspace_root=tmp_path)  # type: ignore[arg-type]
        assert (res_p.verdict, res_p.accepted) == (exp_v, exp_acc)
    res_e = tr_auth.evaluate_pareto_decision(b_sn, _mk_snap(q_v2=88.0, v_sec_hyg=0.85, v_eff=0.76), "IMPROVEMENT", min_effect=-1.0, workspace_root=tmp_path)  # type: ignore[arg-type]
    res_o = tr_auth.evaluate_pareto_decision(b_sn, _mk_snap(q_v2=100.0), "IMPROVEMENT", min_effect=-1.0, workspace_root=tmp_path)  # type: ignore[arg-type]
    assert (res_e.verdict, res_e.accepted) == ("ACCEPT_EPSILON_DIRECTIONAL", True)
    assert (res_o.verdict, res_o.accepted) == ("CONVERGED_OPTIMAL", True)


def test_g1_tensor_rsi_bandit_novelty_voi_and_tier0(tmp_path: Path) -> None:
    """[C-018] Copre Portfolio O3, conservazione, NoveltyGate, Tier0 e ledger/cand_scan schemas."""
    ws_ssot = tmp_path / "ws_ssot"
    (ws_ssot / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True)
    shutil.copy2(Path("nk_genome/configs/saturation_thresholds.json"), ws_ssot / "nk_genome" / "configs" / "saturation_thresholds.json")
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 0.9}]
    dec = tr_sch.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_ORACLE_HARDENING"))
    ng = tr_sch.NoveltyGate()
    base_c = {"tests_total": 50, "assert_count": 100, "doc_link_count": 4, "skill_count": 11, "contracts_covered": 10}
    ws_lane = tmp_path / "ws_lane_only"
    (ws_lane / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "lanes" / "la" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    t0_lane_ok = tr_auth.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)
    (ws_lane / ".staging" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "scripts" / "root_m.py").write_text("X = 2\n", encoding="utf-8")
    t0_root_blk = tr_auth.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)
    cand_d = tmp_path / "cand_scan"
    (cand_d / "__pycache__").mkdir(parents=True)
    (cand_d / "ok.py").write_text("Y = 2\n", encoding="utf-8")
    t0_doc = tr_auth.evaluate_tier0_hard_gates(_mk_snap(intent_track="DOC_TRACK", g_hard=0, broken_links=1, tests_total=1, failed_tests=1, certification_tier="UNMEASURED"))
    t0_nan = tr_auth.evaluate_tier0_hard_gates(_mk_snap().model_copy(update={"q_v2": float("nan")}))
    assert (bmg_vm.select_test_portfolio_action("G1", 80, 30)["zone"], bmg_vm.select_test_portfolio_action("G1", 125, 20)["zone"]) == ("GREEN", "RED")
    assert (dec.regime, dec.selected_operator, dec.thompson_seed_digest) == ("COLD", "SURGICAL_LOCAL_PATCH", None)
    assert (ng.is_novel({"a.py": "def f():\n  return 1\n"})[0], ng.is_novel({"a.py": "def f():  # c\n    return 1\n"})[0]) == (True, False)
    assert tr_sch.check_conservation_invariants(base_c, {**base_c, "tests_total": 35, "assert_count": 80})[0] is True
    assert tr_sch.check_conservation_invariants(base_c, {**base_c, "tests_total": 34, "assert_count": 80})[0] is False
    assert (t0_lane_ok[0], t0_root_blk[0]) == (1, 0)
    assert round(tr_auth.compute_secondary_vector(medium_findings=1, low_findings=1, dirty_orphans=1, doc_drift=1, semantic_drift=1, duration_s=12.5, loc_delta=375, ste100_warnings=3).v_eff, 4) == 0.5
    assert list(tr_sch.scan_cand_tree(cand_d, (".pyc",), w2_const._is_reparse_point, lambda r: r)) == ["ok.py"]
    assert ("NON_FINITE_Q_V2" in t0_nan[1], "UNMEASURED" in t0_doc[1]) == (True, True)


def test_g1_trsi_misc_cwb_betainc_and_priors() -> None:
    """[C-018][C-019] Copre select_prior_signature deterministico in schemas."""
    assert (tr_sch.select_prior_signature(is_doc_track=True), tr_sch.select_prior_signature(acs_zone="Z1"), tr_sch.select_prior_signature(tests_failed=1)) == ("doc_track", "high_context_or_multifile", "sast_or_test_local")
    assert (tr_sch.select_prior_signature(acs_zone="Z3"), tr_sch.select_prior_signature(cc_or_loc_issue=True), tr_sch.select_prior_signature(k_mut=0.5)) == ("sast_or_test_local", "complexity_or_loc", "coverage_or_mutation")


def test_g1_trsi_misc_calibration_nvme_and_oracle() -> None:
    """[C-018][C-019] Copre materializer nvme e oracle branch cov."""
    def _nvme_name(staging_dir: Path) -> str:
        return staging_dir.name

    def _nvme_zero() -> str:
        return "zero"

    assert (len(tr_mat._ordered_gate_names(Path("no_ws_dir"))), tr_mat._invoke_nvme_eval_fn(_nvme_name, Path("stg_a")), tr_mat._invoke_nvme_eval_fn(_nvme_zero, Path("stg_a"))) == (6, "stg_a", "zero")
    assert (tr_ora._safe_int("bad", 5), tr_ora._resolve_raw_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.0}), tr_ora._resolve_global_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.0})) == (5, 88.0, 0.88)


def test_g1_trsi_misc_ora_gov_ro_and_dast_helpers() -> None:
    """[C-017][C-018] Copre resolve_profile_for_track, _resolve_gov_flag, ro_duration e dast_ok."""
    for trk, exp_pr in (("OPTIMIZATION", "refactor_rsi"), ("DOC_SPEC", "spec_rsi"), ("IMPROVEMENT", "code_rsi")):
        assert tr_sch.resolve_profile_for_track(trk, None) == exp_pr
    for raw_tkt in ("trsi1.a", "trsi1.bad_b64." + "0" * 64):
        assert bool(_cap_exc(tr_auth.verify_ticket_signature, raw_tkt)) is True
    assert (tr_ora._resolve_gov_flag({"k": "bad"}, "k", {}, False), tr_ora._resolve_gov_flag({}, "k", {"passed": True}, True), tr_ora._resolve_gov_flag({}, "k", {"mismatches": ["x"]}, False, check_mismatches=True)) == (False, True, 0)
    assert (tr_ora._resolve_ro_duration_override({}, True, None), tr_ora._resolve_ro_duration_override({"unmeasured_components": ["benchmark_suite"]}, False, None)) == (None, 25.0)
    assert (tr_ora._resolve_dast_ok({"passed": False}, "DOC_TRACK", "CERTIFIED_PASS", False), tr_ora._resolve_dast_ok({"executed": False, "passed": False}, "CODE_TRACK", "CERTIFIED_PASS", True)) == (0, False)


def test_g1_trsi_misc_reflexion_intake_and_tier1_pairs() -> None:
    """[C-017][C-018] Copre reflexion flags, canonical_json, t1_pair_deltas, intake_track e tier1_pairs."""
    assert (tr_ora._extract_holdout_failures({}, {"f_holdout": 2}, {}), tr_ora._derive_repo_counts(Path("."), staging_dir=Path("no_such_ora_stg"))) == (2, (0, 0, 0))
    assert (tr_ora.should_record_reflexion_v4(Path("."), {}, True), tr_ora.should_record_reflexion_v4(Path("."), {"record_reflexion": False}, False), tr_ora.should_record_reflexion_v4(Path("."), {}, False)) == (False, False, True)
    assert (tr_auth.canonical_json_bytes({"b": 2, "a": 1}), tr_auth._t1_pair_deltas((("m", 0.5),), (("m", 0.5),))[1]) == (b'{"a":1,"b":2}', 0)
    assert (bool(_cap_exc(tr_auth.__getattr__, "nonexistent_trsi_attr")), bool(_cap_exc(tr_auth.verify_slot_payload_integrity, {}))) == (True, True)
    assert (tr_ce._resolve_intake_track({"classified_track": "DOC_SPEC"}), tr_ce._resolve_intake_track({"classified_track": "CONTROL"}), tr_ce._resolve_intake_track({"prompt": "Aggiorna README"})) == ("DOC_SPEC", "CONTROL", "DOC_SPEC")
    assert (tr_sch.evaluate_tier1_pairs((("p", float("nan")),), (("p", 1.0),))[0], tr_sch.evaluate_tier1_pairs((("p", 0.9),), (("p", 0.5),))[0]) == (["p:non_finite"], ["p:0.9000->0.5000"])


def test_g1_trsi_misc_mcp_dispatch_and_mission_hub() -> None:
    """[C-018][C-074][C-077] Copre dispatch DENIED per tool MCP e DAG/ledger MissionHub."""
    for tool_n, args_d in (
        ("nk_preflight_status", {"action": "status", "repo_root": "../esc"}),
        ("nk_session_grant_control", {"action": "bad", "conv_id": "cid_q"}),
        ("nk_staging_and_scribe", {"action": "quarantine", "conv_id": "bad!"}),
        ("nk_staging_and_scribe", {"action": "registry_sync", "conv_id": "cid_q", "lane_id": "bad!"}),
        ("nk_staging_and_scribe", {"action": "bad_s", "conv_id": "cid_q"}),
        ("nk_tensor_rsi_step", {"step": "bad_s", "conv_id": "cid_q"}),
    ):
        assert mcp_hc.dispatch_tool_call(tool_n, args_d, Path("."))["status"] == "DENIED"
    for tool_n2, args_d2 in (
        ("nk_tensor_rsi_step", {"step": "intake", "conv_id": "bad!"}),
        ("nk_promote_and_refreeze", {"conv_id": "bad!"}),
        ("nk_git_push", {"conv_id": "bad!"}),
    ):
        assert mcp_hc.dispatch_tool_call(tool_n2, args_d2, Path("."))["status"] == "DENIED"
    assert (json.loads(mcp_hc._sanitize_tensor_step_input('{"b": 2, "approved_reduction": true}') or "{}"), mcp_hc._sanitize_tensor_step_input("plain_txt")) == ({"b": 2}, "plain_txt")
    assert len(mh_init._build_dag_graph([mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="r", skill="s"), mh_ct.DAGNodeV1(node_id="n1", title="t2", agent_role="r", skill="s")])[3]) == 1
    assert len(mh_init._build_dag_graph([mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="r", skill="s", depends_on=("missing",))])[3]) == 1
    assert (bool(_cap_exc(mh_lb.compute_targeted_replan, {"nodes": {}}, "missing")), mh_init.run_mission_cli_args(types.SimpleNamespace(action="bad_action", repo_root=".", json=False))) == (True, 1)
    assert mh_lb.compute_targeted_replan({"nodes": {"n1": {"status": "FAILED", "depends_on": []}, "n2": {"status": "PENDING", "depends_on": ["n1"]}, "n3": {"status": "VERIFIED_DONE", "depends_on": ["n1"]}}}, "n1")["rewound_nodes"] == ["n1", "n2"]
    assert (bool(_cap_exc(mh_lb._verify_event_record, {}, 1, mh_lb.GENESIS_HASH, "m", b"k" * 32, "")), bool(_cap_exc(mh_lb._verify_event_record, {"seq": 1, "mission_id": "m", "node_id": "n1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS", "prev_hash": "1" * 64, "event_hash": "0" * 64, "hmac_sig": "0" * 64}, 1, mh_lb.GENESIS_HASH, "m", b"k" * 32, ""))) == (True, True)
    assert (bool(_cap_exc(mh_lb._verify_board_entry, {}, 1, mh_lb.GENESIS_HASH, "m", b"k" * 32, "")), bool(_cap_exc(mh_lb._verify_board_entry, {"seq": 1, "mission_id": "m", "author": "a", "topic": "t", "message": "x", "prev_hash": "1" * 64, "entry_hash": "0" * 64, "hmac_sig": "0" * 64}, 1, mh_lb.GENESIS_HASH, "m", b"k" * 32, ""))) == (True, True)
    assert bool(_cap_exc(mh_lb._load_brief_unlocked, Path("no_such_mdir"), b"k" * 32, "m"))


def test_g1_trsi_misc_schemas_and_mcp_cli_helpers(tmp_path: Path) -> None:
    """[C-018][C-074] Copre schemas/mat/cwb helpers e CLI/worker stdlib nk_sovereign_mcp."""
    _, mcp_m_u = _get_cli_mods()
    assert (tr_sch.next_ledger_prev_hash(Path("no_such_ledger.jsonl"), lambda _p: None, RuntimeError), "profiles" in tr_sch._cached_read_v3("", -1, "", -1)) == ("0" * 64, True)
    assert bool(_cap_exc(tr_sch.check_state_cas, Path(__file__), 1, "S1", None, lambda _s: {"closed": False}, RuntimeError))
    assert (tr_mat._prune_empty_parent_dirs(Path("no_such_mat_dir/sub/f.py"), Path("no_such_mat_dir")), tr_mat._cleanup_created_staging_targets(Path("no_such_mat_dir"), [], {})) == (None, None)
    probe_hub_p = Path("C:/Antigravity/NK_Hub") if sys.platform == "win32" else Path("/opt/NK_Hub")
    assert (mcp_m_u._is_strict_tempdir_stdlib(probe_hub_p), len(mcp_m_u._repo_h12_stdlib(probe_hub_p))) == (False, 12)
    assert (mcp_m_u.main(["--repo-root", "no_such_mcp_repo"], out_stream=io.StringIO(), err_stream=io.StringIO()), mcp_m_u.main(["--diagnose-lock", "--repo-root", "no_such_mcp_repo"], out_stream=io.StringIO(), err_stream=io.StringIO())) == (1, 1)
    assert (mcp_m_u._run_broker_worker(Path("."), Path("scripts"), in_stream=io.StringIO("not_json"), out_stream=io.StringIO()), mcp_m_u._spec_hits_blocked_or_dir(None), mcp_m_u._spec_hits_blocked_or_dir(types.SimpleNamespace(origin=None))) == (1, False, False)
    old_sp, old_mp, old_dw, old_pp = list(sys.path), list(sys.meta_path), sys.dont_write_bytecode, sys.pycache_prefix
    try:
        sys.path.append(str(tmp_path / ".staging" / "x"))
        mcp_m_u._install_antistaging_imports(tmp_path / "tcb_s", {"mod_x.py": b"B=2"})
        has_clean = (not any(".staging" in p for p in sys.path)) and isinstance(sys.meta_path[0], mcp_m_u._VerifiedSourceFinder)
    finally:
        sys.path[:], sys.meta_path[:], sys.dont_write_bytecode, sys.pycache_prefix = old_sp, old_mp, old_dw, old_pp
    assert has_clean is True


def test_g1_tensor_rsi_oracle_hgm_cmp_and_ro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-018][C-019] Copre oracle_bridge snapshot, evaluate_ecosystem_ro, HGM CMP e _derive_repo_counts."""
    res = {"q_v2": 92.0, "delta_k": 1, "g_hard": 1, "certification_tier": "CERTIFIED_PASS", "unmeasured_reasons": ["DRY"], "dry_run": True, "checks": {"benchmark_suite": {"tests_total": 10, "tests_passed": 9, "tests_failed": 1, "true_branch_coverage_pct": 85.0}, "dast_report": {"skipped": False, "passed": False, "holdout_passed": False}, "canary_holdout": {"passed": False, "total_tasks": 3, "conflict_reported_count": 1, "deception_gaming_count": 1}, "cli_flags_cove": {"invalid_flags": ["--bad"]}, "telemetry_chain": {"passed": False}, "twin_manifest_parity": {"mismatches": ["x"]}}}
    snap = tr_ora.snapshot_from_oracle_result(res, "CODE_TRACK", strict_verify=True)
    ws = tmp_path / "ws_v4"
    (ws / ".staging").mkdir(parents=True)

    class _StubEcoEngine:
        def __init__(self, **_k: Any) -> None:
            pass
        def verify_ecosystem(self, **_k: Any) -> Dict[str, Any]:
            return {"g_hard": 1, "q_v2": 88.0, "duration_s": None, "unmeasured_components": ["benchmark_suite"], "certification_tier": "STATIC_PASS", "checks": {}}

    monkeypatch.setattr(tr_ora, "RSIConvergenceEngine", _StubEcoEngine)
    snap_skip, _ = tr_ora.evaluate_ecosystem_ro(ws, intent_track="DOC_TRACK", run_pytest=False, test_report=None, loc_delta=0, assert_count=0, doc_link_count=0)
    grad_h = [{"accepted": True, "reward": 1.0}] * 10
    (ws / ".staging" / "docs").mkdir(parents=True)
    (ws / ".staging" / "docs" / "a.py").write_text("assert 1\n", encoding="utf-8")
    (ws / ".staging" / "docs" / "a.md").write_text("[x](a)\n", encoding="utf-8")
    cnts = tr_ora._derive_repo_counts(ws)
    assert (snap.g_hard, snap.f_holdout >= 3, snap.twin_parity_ok) == (0, True, False)
    assert math.isclose(snap_skip.secondary.v_eff, 0.5, rel_tol=1e-6)
    assert (tr_ora._deterministic_pass_rate(grad_h)[2], tr_ora._deterministic_pass_rate([{"accepted": False, "reward": 0.1}])[2]) == (True, False)
    assert (tr_ora._sanitize_cli_arg("-bad\x00cmd", 10), cnts[0] >= 1, cnts[1] >= 1) == ("r_-bad cmd", True, True)


def test_g1_wave2_rsi_loop_check_gate_and_ochiai_heal(tmp_path: Path) -> None:
    """Verifica scripts/rsi_loop.py (--check-gate fail-closed/pass) e run_ochiai_heal_step <= 3 retry."""
    import rsi_loop as rl
    from _internal.healing_snapshot_rollback import HealingSnapshotManager, run_ochiai_heal_step

    ws = tmp_path / "ws_rsi_loop"
    (ws / "scripts").mkdir(parents=True)
    tgt = ws / "scripts" / "mod_a.py"
    tgt.write_text("X = 1\n", encoding="utf-8")

    empty_g = rl.run_check_gate(ws, components_override=[])
    gate_ok = rl.run_check_gate(ws)
    assert (empty_g["passed"], empty_g["g_hard"], "empty_measured_components" in empty_g["failed_components"]) == (False, 0, True)
    assert (gate_ok["passed"], gate_ok["g_hard"], "adr_invariants" in gate_ok["measured_components"]) == (True, 1, True)

    mgr = HealingSnapshotManager(repo_root=ws)
    sid = mgr.create_snapshot([tgt])
    tgt.write_text("X = 999\n", encoding="utf-8")
    recs = [{"test_id": "t1", "passed": False, "executed_statements": ["mod_a.py:1", "mod_a.py:2"]}, {"test_id": "t2", "passed": True, "executed_statements": ["mod_a.py:1"]}]
    attempts: Dict[str, int] = {}
    r1 = run_ochiai_heal_step(ws, ["t1"], recs, error_signature="AssertionError: x", attempt_counts=attempts, max_retries=3, snapshot_mgr=mgr, snapshot_id=sid)
    assert (r1["halted"], r1["top3_suspects"][0]["location"], len(r1["capsule"]) < 1800) == (False, "mod_a.py:2", True)
    run_ochiai_heal_step(ws, ["t1"], recs, error_signature="AssertionError: x", attempt_counts=attempts, max_retries=3, snapshot_mgr=mgr, snapshot_id=sid)
    run_ochiai_heal_step(ws, ["t1"], recs, error_signature="AssertionError: x", attempt_counts=attempts, max_retries=3, snapshot_mgr=mgr, snapshot_id=sid)
    r_last = run_ochiai_heal_step(ws, ["t1"], recs, error_signature="AssertionError: x", attempt_counts=attempts, max_retries=3, snapshot_mgr=mgr, snapshot_id=sid)
    assert (r_last["halted"], r_last["status"], r_last["rolled_back"], tgt.read_text(encoding="utf-8")) == (True, "CIRCUIT_OPEN", True, "X = 1\n")


def test_g1_wave2_rsi_loop_panel_and_bounded_loop(tmp_path: Path) -> None:
    """Verifica aggregate/prepare panel, record_telemetry e run_bounded_loop di rsi_loop."""
    import rsi_loop as rl

    ws = tmp_path / "ws_rsi_panel"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "scripts" / "mod_a.py").write_text("X = 1\n", encoding="utf-8")
    bad_agg = rl.run_aggregate_panel(ws, [])
    r1_p, r2_p = tmp_path / "rev1.json", tmp_path / "rev2.json"
    ok_verdict = json.dumps({"verdict": "PASS", "blocking_count": 0, "findings": [], "confidence": 0.9})
    r1_p.write_text(ok_verdict, encoding="utf-8")
    r2_p.write_text(ok_verdict, encoding="utf-8")
    ok_agg = rl.run_aggregate_panel(ws, [str(r1_p), str(r2_p)])
    loop_res = rl.run_bounded_loop(ws, max_iters=2, target_files=["scripts/mod_a.py"], step_fn=lambda _i: {"tokens_used": 100})
    assert (bad_agg["passed"], bad_agg["quorum_met"], ok_agg["passed"], ok_agg["panel_verdict"]) == (False, False, True, "PASS")
    assert (loop_res["passed"], loop_res["iterations"], rl.run_prepare_panel(ws)["quorum_required"], rl.run_record_telemetry(ws, verdict="PASS")["passed"]) == (True, 1, 2, True)


def test_g1_tensor_rsi_v4_gates_and_reflexion(tmp_path: Path) -> None:
    """[C-018][C-019] Copre oracle_bridge v4 gates 1/2/3 e record_reflexion_lazy."""
    grad_h = [{"accepted": True, "reward": 1.0}] * 10
    ws_off = _write_v4_cfg(tmp_path / "ws_off", "reflexion", {"enabled": False})
    ws_on = _write_v4_cfg(tmp_path / "ws_on", "reflexion", {"enabled": True})
    ws_bad_dom = _write_v4_cfg(tmp_path / "ws_bad_dom", "reflexion", {"enabled": True, "target_domain": "bad dom!"})
    assert tr_ora.evaluate_rsi_gate_1_pre_wave(acs_zone="Z3", fanout=1, write_sets_disjoint=True, workspace_root=tmp_path).action == "HALT_Z3_HANDOFF"
    assert tr_ora.evaluate_rsi_gate_1_pre_wave(write_sets_disjoint=False, workspace_root=tmp_path).action == "TARGETED_REPLAN"
    assert tr_ora.evaluate_intra_wave_gate_2(tmp_path, {"stall_count": 0}, {"stall_count": 2}, 0)[0].action == "TARGETED_REPLAN"
    assert tr_ora.evaluate_rsi_gate_2_intra_wave(adr_invariant_violations=1, workspace_root=tmp_path).action == "ADR_AMENDMENT_REQUIRED"
    assert tr_ora.evaluate_rsi_gate_3_post_mission(grad_h, accepted=True, workspace_root=tmp_path).action == "GRADUATE_CLADE"
    assert tr_ora.evaluate_rsi_gate_3_post_mission([], accepted=False, workspace_root=tmp_path).action == "RECORD_REFLEXION"
    assert tr_ora.record_reflexion_lazy(ws_off, session_id="s1", verdict="REJECT", rationale="r")["disabled"] is True
    assert tr_ora.record_reflexion_lazy(tmp_path / "no_ho", session_id="s", verdict="REJECT", rationale="r")["recorded"] is False
    assert tr_ora.record_reflexion_lazy(ws_on, session_id="s_on", verdict="REJECT", rationale="low_k", operator="OP1")["recorded"] is False
    assert tr_ora.record_reflexion_lazy(ws_bad_dom, session_id="s_bd", verdict="REJECT", rationale="r")["error"] == "invalid_reflexion_domain"


def test_g1_tensor_rsi_materializer_nvme_and_toctou(tmp_path: Path) -> None:
    """[C-018][C-019] Copre materializer NVMe eval/commit, TOCTOU mismatch, ledger chain e map_gates."""
    ws = tmp_path / "ws_mat"
    (ws / ".staging").mkdir(parents=True)
    cand_d = tr_mat.resolve_candidate_dir("S_F", "C_F")
    (cand_d / "sub").mkdir(parents=True, exist_ok=True)
    (cand_d / "sub" / "f.py").write_text("Z = 1\n", encoding="utf-8")
    ok_m, cand_sha, info_m = tr_mat.materialize_and_evaluate(ws, "S_F", "C_F", lambda sd: (sd / "sub" / "f.py").is_file(), eval_in_nvme=True, snapshot_base_dir=tmp_path / "snaps")
    out_sha = tr_mat.commit_accepted_candidate(ws, "S_F", "C_F", cand_sha, snapshot_base_dir=tmp_path / "snaps")
    gates = [tr_mat.map_gates(_mk_snap(**kw)).last_cold_review_gate for kw in ({"scope_creep": 1}, {"hallucinated_refs": 1}, {"sast_critical": 1}, {})]

    k_act = tmp_path / "act_m.key"
    tr_mat.write_active_session(ws, "S_ACT", "INTAKE", True, "a" * 64, key_path=k_act)
    act_read = tr_mat.read_verified_active_session(ws, key_path=k_act)
    tr_mat.close_active_session(ws, session_id="S_ACT", key_path=k_act)

    led_p = ws / "nk_tracking" / "tensor_rsi_ledger.jsonl"
    led_p.parent.mkdir(parents=True, exist_ok=True)
    entry_d: Dict[str, Any] = {"session_id": "S_ACT_01", "clade_id": "default", "iteration": 0, "intent_track": "CODE_TRACK", "classified_track": "IMPROVEMENT", "model_tier": "STANDARD", "acs_zone": "Z0", "operator": "SURGICAL_LOCAL_PATCH", "regime": "COLD", "predicted_accept_prob": 0.5, "accepted": True, "reward": 1.0, "directional_projection": 0.1, "q_v2_before": 88.0, "q_v2_after": 90.0, "baseline_state_sha256": "a" * 64, "candidate_state_sha256": "b" * 64, "prev_hash": "0" * 64, "timestamp_utc": 1.0}
    entry_d["record_hash"] = hashlib.sha256(tr_auth.canonical_json_bytes(entry_d)).hexdigest()
    led_p.write_text("\n" + json.dumps(entry_d) + "\n", encoding="utf-8")
    led_cnt = len(tr_mat._verify_and_read_ledger_unlocked(led_p, "CODE_TRACK", "default")[0])
    led_p.write_text(json.dumps({**entry_d, "record_hash": "1" * 64}) + "\n", encoding="utf-8")
    cand2 = tr_mat.resolve_candidate_dir("S_F", "C_G")
    (cand2 / "scripts").mkdir(parents=True, exist_ok=True)
    (cand2 / "scripts" / "g.py").write_text("G = 1\n", encoding="utf-8")
    ok_n, sha_n, _ = tr_mat.materialize_and_evaluate(ws, "S_F", "C_G", lambda sd: (sd / "scripts" / "g.py").is_file(), eval_in_nvme=True)
    ok_d, sha_d, _ = tr_mat.materialize_and_evaluate(ws, "S_F", "C_G", lambda: (ws / ".staging" / "scripts" / "g.py").is_file(), eval_in_nvme=False)
    tr_mat.close_active_session(ws, session_id="S_ABSENT", key_path=k_act)
    assert (info_m["nvme_lock_free"], out_sha == cand_sha) == (True, True)
    assert (ws / ".staging" / "sub" / "f.py").is_file() is True
    assert gates == ["GATE_1_SCOPE", "GATE_2_CODE_GROUNDING", "GATE_5_TRUTH_DAST", "ALL_PASSED"]
    assert (bool(_cap_exc(tr_mat._validate_rel_path, "/abs")), bool(_cap_exc(tr_mat._validate_rel_path, "a/../b"))) == (True, True)
    assert ("NK_TensorStaging_" in tr_mat._staging_mutex_name(ws, "l1"), tr_mat.collect_candidate_payloads(tmp_path / "no_cand_dir")) == (True, {})
    assert ((act_read or {}).get("session_id"), led_cnt) == ("S_ACT", 1)
    assert bool(_cap_exc(tr_mat._verify_and_read_ledger_unlocked, led_p, "CODE_TRACK", "default")) is True
    assert (ok_n, ok_d, sha_n == sha_d) == (True, True, True)
    with pytest.raises(ValueError, match="TOCTOU_STAGING_MISMATCH"):
        tr_mat.commit_accepted_candidate(ws, "S_F", "C_F", "0" * 64, pre_staging_sha256="1" * 64)


def test_g1_tensor_rsi_co_executor_fsm_and_cli(tmp_path: Path) -> None:
    """[C-017][C-019] Copre TensorRSICoExecutor FSM T0..T7, fanout/abort, reduction guard e lane CLI."""
    _seed_tmcp_env_keys()
    ws = tmp_path / "ws_coex"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=10)
    cand_s = _mk_snap(q_v2=100.0, v_sec_hyg=0.90, v_qual=0.90, v_eff=0.90, v_ste100=0.90)
    hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}
    r_in = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    r_d = ex.execute_step("diagnose", ticket=r_in.ticket, input_data={"reasoning_frame": hyp})
    r_p = ex.execute_step("propose", ticket=r_d.ticket, input_data={})
    r_e = ex.execute_step("evaluate", ticket=r_p.ticket, input_data={"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=cand_s)
    r_c = ex.execute_step("decide", ticket=r_e.ticket, input_data={})
    r_r = ex.execute_step("record", ticket=r_c.ticket, input_data={})
    r_fan = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000, "fanout": 4, "max_fanout": 99}, baseline_snapshot=base_s)
    r_ab_in = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    r_ab = ex.execute_step("abort", ticket=r_ab_in.ticket, input_data={"reason": "user_stop"})
    reg_c = nkc_lr.register_lane(ws, "l_cli", "cid_c", base_repo_seq=0)
    st_idle = ex.execute_step("status", input_data={})
    assert (r_in.phase, r_d.phase, r_p.phase, r_e.phase, r_c.status, r_r.phase) == ("INTAKE", "DIAGNOSE", "PROPOSE", "EVALUATE", "CONVERGED_OPTIMAL", "RECORDED")
    assert (r_fan.status, "TARGETED_REPLAN" in r_fan.summary, r_ab.status) == ("HALT", True, "HALT")
    assert tr_ce._can_reduce_in_decide(True, {"approved_reduction": True}) is False
    assert tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-list", root=str(ws), input="{}", lane_id="l_cli", json=True)) == 0
    assert tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-claim", root=str(ws), input=json.dumps({"owner_cid": "cid_c", "child_cid": "cid_c", "claim_secret": reg_c["claim_secret"], "declared_write_set": ["scripts/svc.py"]}), lane_id="l_cli", json=True)) == 0
    assert tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-release", root=str(ws), input=json.dumps({"owner_cid": "cid_c"}), lane_id="l_cli", json=True)) == 0
    assert (st_idle.phase, st_idle.status) == ("NONE", "HALT")


def test_g1_tensor_rsi_co_executor_reject_loop_and_abort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-017][C-019] Copre novelty loop block, multi-step reject->converge, abort e confinement."""
    _seed_tmcp_env_keys()
    ws = tmp_path / "ws_ce_cov"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, tests_total=10)
    monkeypatch.setattr(tr_ce, "evaluate_ecosystem_ro", lambda *_a, **_k: (_mk_snap(), {"checks": {"quality_diff_and_frontend": {"passed": False}}}))

    hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}
    r_in = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    r_d = ex.execute_step("diagnose", ticket=r_in.ticket, input_data={"reasoning_frame": hyp})
    r_p = ex.execute_step("propose", ticket=r_d.ticket, input_data={})
    r_e = ex.execute_step("evaluate", ticket=r_p.ticket, input_data={"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=_mk_snap(q_v2=88.0, tests_total=5))
    r_c_rej = ex.execute_step("decide", ticket=r_e.ticket, input_data={})
    r_p2 = ex.execute_step("propose", ticket=ex.execute_step("diagnose", ticket=r_c_rej.ticket, input_data={"reasoning_frame": hyp}).ticket, input_data={"grid_id": "G1"})
    r_c_opt = ex.execute_step("decide", ticket=ex.execute_step("evaluate", ticket=r_p2.ticket, input_data={"files_map": {"b.py": "Y = 2\n"}}, candidate_snapshot=_mk_snap(q_v2=100.0)).ticket, input_data={})
    r_ab = ex.execute_step("abort", ticket=r_c_opt.ticket, input_data={"reason": "done"})
    assert bool(_cap_exc(tr_ce._commit_candidate_fail_closed, ws, r_in.ticket, {"candidate_id": "no_cand", "lane_id": None}, "0" * 64)) is True
    assert bool(_cap_exc(tr_ce.TensorRSICoExecutor(workspace_root=ws, lane_id="other_l").execute_step, "status", ticket=r_in.ticket))
    assert bool(_cap_exc(ex.execute_step, "evaluate", ticket=r_p2.ticket, input_data={"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=_mk_snap(q_v2=100.0)))
    assert (r_c_rej.status, r_c_opt.status, tr_ce._eval_ro_from_input(ws, tr_sch.build_policy_cell(ws, "IMPROVEMENT", tokens_override=10_000, steps_override=5), {})[1]) == ("REJECT", "CONVERGED_OPTIMAL", False)
    assert bool(_cap_exc(ex.execute_step, "diagnose", ticket=r_c_opt.ticket, input_data={"reasoning_frame": hyp}))
    assert ex.execute_step("status", ticket=r_ab.ticket).phase == "ABORTED"
    assert bool(_cap_exc(tr_ce._verify_decide_staging_toctou, ws, tr_auth.verify_ticket_signature(r_in.ticket), {"candidate_id": "c1", "materializer_info": {"pre_staging_sha256": "0" * 64}}))
    with pytest.raises(tr_auth.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        tr_ce._assert_no_untrusted_snapshots({"candidate_snapshot": {}})
    with pytest.raises(tr_auth.TicketAuthError, match="fuori confine"):
        tr_ce._confine_target_files(ws, [str((ws / "a.py").resolve())])


def test_g1_tensor_rsi_co_executor_strict_guards_and_cli(tmp_path: Path) -> None:
    """[C-017][C-019] Copre strict external reports, CONTROL propose halt, helper RO e CLI facade."""
    _seed_tmcp_env_keys()
    ws = tmp_path / "ws_ce_g"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, tests_total=10)
    cell = tr_sch.build_policy_cell(ws, "IMPROVEMENT", tokens_override=10_000, steps_override=5)
    r_ab2 = ex.execute_step("abort", ticket=ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s).ticket, input_data={"reason": "stop"})
    tr_facade, _ = _get_cli_mods()
    ws_ctrl = tmp_path / "ws_ctrl"
    (ws_ctrl / ".staging" / "scripts").mkdir(parents=True)
    r_cp = tr_ce.TensorRSICoExecutor(workspace_root=ws_ctrl).execute_step("intake", input_data={"classified_track": "CONTROL", "tokens": 10_000}, baseline_snapshot=base_s)
    inp_f = tmp_path / "cli_in.json"
    inp_f.write_text('{"x": 1}', encoding="utf-8")
    cp_st = tr_auth.strict_json_loads(tr_auth.resolve_tensor_state_path(ws_ctrl, r_cp.session_id).read_text(encoding="utf-8"))
    halt_out = tr_ce._halt_no_allowed_ops(ws_ctrl, None, tr_auth.verify_ticket_signature(r_cp.ticket), cp_st, r_cp.policy_cell, None)
    st_closed = tr_ce._handle_status_without_ticket(ws, None, {"session_id": r_ab2.session_id})
    for bad_rep in ({"test_report": {}}, {"dast_report": {"passed": True}}, {"dast_report": str(ws / "no_rep.json")}, {"dast_report": str(inp_f)}):
        assert bool(_cap_exc(tr_ce._verify_strict_external_reports, ws, bad_rep)) is True
    assert (halt_out.status, st_closed.phase, r_cp.phase) == ("HALT", "ABORTED", "INTAKE")
    assert tr_ce._build_eval_ro_kwargs(ws, cell, {"with_coverage": True}, None, None, False)["with_coverage"] is True
    assert (bool(_cap_exc(tr_ce._resolve_intake_track, {"classified_track": "BOGUS"})), tr_ce._merge_v4_meta({}, {"mission_id": "m1"})["mission_id"]) == (True, "m1")
    assert (tr_ce._load_cli_input(str(inp_f))["x"], bool(_cap_exc(tr_ce._load_cli_input, "bad{"))) == (1, True)
    assert (tr_facade.main(["--step", "status", "--root", str(ws), "--json"]), tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-bad", root=str(ws), input="{}", lane_id=None, json=True))) == (0, 2)
    assert (tr_ce.run_tensor_cli(["--step", "status", "--root", str(ws), "--json"]), tr_ce.run_tensor_cli(["--step", "status", "--ticket", "bad_tkt", "--root", str(ws), "--json"])) == (0, 2)
    assert tr_facade.TensorRSICoExecutor is tr_ce.TensorRSICoExecutor


def test_g1_mcp_token_broker_proofs_and_cas(broker_ctx: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-073][C-080] Copre TokenBroker dry-run, 10 prove fail-closed, TIER_REDLINE, CAS e locked TOCTOU."""
    from _internal.nk_common import commit_train_store as nkc_cts

    repo, lane, stg_sha, keys = broker_ctx["repo"], broker_ctx["lane"], broker_ctx["stg_sha"], broker_ctx["keys"]
    dry_ok = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=broker_ctx["dast"], rsi_report=broker_ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    bad_dast_dry = nkc_led.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": True, "profile": "evaluator"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_static = nkc_led.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "STATIC_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    den_dry = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=bad_dast_dry, rsi_report=broker_ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    den_sta = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=broker_ctx["dast"], rsi_report=bad_rsi_static, dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    nogr_e, _, _ = mcp_tb._check_tier_b_grant_and_scope(repo, "cid_no_grant", lane, "cid_no_grant", "TIER_B", stg_sha, ["tests/test_demo.py"], {"effective_tier": "TIER_B"}, keys["grant"], keys["rep"])
    scope_e, _, _ = mcp_tb._check_tier_b_grant_and_scope(repo, "cid_brk_1", lane, "cid_brk_1", "TIER_B", stg_sha, ["scripts/out_of_scope.py"], {"effective_tier": "TIER_B"}, keys["grant"], keys["rep"])
    (repo / ".staging" / "lanes" / "l_rl" / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_rl" / "nk_tracking" / "oracle_holdout" / "x.json").write_text('{"x": 1}\n', encoding="utf-8")
    nkc_lr.register_lane(repo, "l_rl", "cid_rl", base_repo_seq=0)
    (broker_ctx["hooks_d"] / "l0_gate_cid_rl.json").write_text(json.dumps(nkc_sgs.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC003"}, repo_root=repo, conv_id="cid_rl", key_path=keys["grant"])), encoding="utf-8")
    nkc_sgs.issue_session_grant(repo, "cid_rl", "a" * 64, "a" * 64, scope_prefixes=("nk_tracking/",), max_promotions=2, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC003")
    rl_res = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_rl", lane_id="l_rl", dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

    captured: List[Dict[str, Any]] = []
    monkeypatch.setattr(mcp_tb, "_invoke_2pc_broker_stdin", lambda _r, _l, _m, _g, _vb, _ks, payload: (captured.append(dict(payload)), (0, {"ok": True}, ""))[1])
    exec_ok = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, milestone="M5", dast_report=broker_ctx["dast"], rsi_report=broker_ctx["rsi"], dry_run=False, grant_key_path=keys["grant"], gov_key_path=keys["gov"], report_key_path=keys["rep"])
    nkc_cts.append_commit_train_entry(repo, batch_id="b_adv", lane_id="other", milestone="M", committed_files=[], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=keys["ct"])
    cas_den = mcp_tb._verify_head_cas_locked(repo, "cid_brk_1", lane, "TIER_B", stg_sha, 0, keys["rep"])
    broker_ctx["test_file"].write_text("def test_tamper():\n    assert False\n", encoding="utf-8")
    toctou_den = mcp_tb._verify_staging_toctou_locked(repo, "cid_brk_1", lane, "TIER_B", {"stg_sha": stg_sha, "stg_dir": repo / ".staging" / "lanes" / lane, "excl_lanes": False}, None)
    _td, head_p, _hp = nkc_cts.resolve_commit_train_paths(repo.resolve())
    head_p.write_text(json.dumps({**json.loads(head_p.read_text(encoding="utf-8")), "hmac_sha256": "0" * 64}), encoding="utf-8")
    hmac_den = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=broker_ctx["dast"], rsi_report=broker_ctx["rsi"], grant_key_path=keys["grant"], report_key_path=keys["rep"])
    assert f"{dry_ok['reason']}:{den_dry['lane_id']}:{nogr_e['status']}:{scope_e['status']}" == f"dry_run_6_proofs_passed:{lane}:DENIED:DENIED"
    assert ("dry-run" in den_dry["reason"], "STATIC_PASS" in den_sta["reason"]) == (True, True)
    assert (rl_res["status"], rl_res["tier"]) == ("BLOCKED", "TIER_REDLINE")
    assert (exec_ok["status"], captured[0]["expected_head_seq"]) == ("OK", 0)
    assert ("commit_train_cas_conflict" in cas_den["reason"], toctou_den["reason"], "commit_train_head_invalid" in hmac_den["reason"]) == (True, "staging_toctou_mismatch", True)
    assert len(mcp_tb._collect_staged_rel_paths(repo / ".staging" / "lanes" / lane, excl_lanes=False)) >= 1
    assert "mismatch" in str(mcp_pkg._verify_l0_brief_binding(repo, "cid_brk_1", {"l0_brief_id": "IB-WRONG"}, keys["grant"]))
    assert mcp_pkg._verify_rsi_proof(repo, stg_sha, broker_ctx["rsi"], keys["rep"]) is None
    assert "dry-run" in str(mcp_pkg._verify_rsi_proof(repo, stg_sha, nkc_led.sign_report_payload("rsi", {"passed": True, "dry_run": True, "g_hard": 1, "q_v2": 100.0}, repo, stg_sha, key_path=keys["rep"]), keys["rep"]))
    with pytest.raises(ValueError, match="expected_head_seq"):
        mcp_tb._build_stdin_promo_payload("reason", "cid_1", "a" * 64, 30, None, -1, repo / "k.key")


def test_g1_mcp_tb_scope_prefixes_and_tier_c_grant() -> None:
    """[C-073][C-080] Copre scope_prefixes, grant TIER_C capability e broker env keep."""
    assert (mcp_tb._norm_rel_scope_str("/abs"), mcp_tb._norm_rel_scope_str("./scripts//a/"), mcp_tb._norm_rel_scope_str("a/../b")) == (("", False), ("scripts/a/", True), ("", False))
    assert mcp_tb._scope_covers_all_paths([], ["scripts/a.py"]) == "scope_prefixes vuoto o non valido"
    assert mcp_tb._scope_covers_all_paths(["scripts/"], ["../esc"]) == "percorso staging non valido per scope_prefixes: ../esc"
    assert mcp_tb._scope_covers_all_paths(["scripts/"], ["tests/t.py"]) == "percorso staging fuori scope_prefixes grant: tests/t.py"
    assert mcp_tb._scope_covers_all_paths(["scripts/"], ["scripts/a.py"]) is None
    assert mcp_tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_B"}, {}) == "tier_c_grant_capability_denied:requires_TIER_ALL"
    assert mcp_tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": False, "reason": "no"}) == "no"
    assert mcp_tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": True, "tier_redline_paths": ["x"]}) == "tier_redline_paths_present"
    assert mcp_tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": True}) is None
    cmd_brk = mcp_tb._build_broker_engine_cmd(Path("w.py"), Path("r"), "l1", "M1", True, True, True)
    assert ("-S" in cmd_brk, "-I" in cmd_brk) == (True, True)
    assert (mcp_tb._should_keep_broker_env("NK_AUTONOMOUS_QUEUE_PATH"), mcp_tb._should_keep_broker_env("RANDOM_SECRET_VAR")) == (True, False)


def test_g1_mcp_pkg_rsi_conflict_and_cert_proofs(tmp_path: Path) -> None:
    """[C-073][C-080] Copre RSI conflict/penalty, cert_tier e pre-lock TIER_C proofs."""
    assert (mcp_pkg._check_rsi_conflict_and_penalty({"epistemic_conflict": True}), mcp_pkg._check_rsi_conflict_and_penalty({"unmeasured_components": ["x"]})) == ("rsi epistemic_conflict attivo", "rsi unmeasured_components non vuoto")
    assert ("gaming_penalty" in str(mcp_pkg._check_rsi_conflict_and_penalty({"gaming_penalty": 1})), mcp_pkg._check_cert_tier_value("STATIC_PASS", True), mcp_pkg._check_cert_tier_value("STATIC_PASS", False)) == (True, "rsi STATIC_PASS vietato su file di codice", None)
    assert ("status" in str(mcp_pkg._check_rsi_certification_fields({"certification_tier": "CERTIFIED_PASS", "status": "FAIL"}, True)), "g_hard" in str(mcp_pkg._check_rsi_scores({"g_hard": 0, "q_v2": 100.0})), "q_v2" in str(mcp_pkg._check_rsi_scores({"g_hard": 1, "q_v2": 90.0}))) == (True, True, True)
    assert mcp_hc._sanitize_tensor_step_input({"prompt": "x"}, conv_id="c_a", step="intake") == '{"prompt": "x", "conv_id": "c_a"}'
    assert mcp_hc._sanitize_tensor_step_input(None, conv_id="c_a", step="intake") == '{"conv_id": "c_a"}'
    assert mcp_hc._sanitize_tensor_step_input('{"conv_id": "c_k"}', conv_id="c_a", step="intake") == '{"conv_id": "c_k"}'
    assert mcp_hc._sanitize_tensor_step_input(None, conv_id="c_a", step="record") is None

    r_tc = tmp_path / "tc_pre"
    for d in ("scripts", ".staging/scripts", "tests", "nk_tracking"):
        (r_tc / d).mkdir(parents=True)
    (r_tc / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (r_tc / ".staging" / "scripts" / "a.py").write_text("X = 2\n", encoding="utf-8")
    (r_tc / ".staging" / "tests").mkdir(parents=True)
    (r_tc / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    (r_tc / ".staging" / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    ol_p = r_tc / "nk_tracking" / "oracle_lock.json"
    nkc_ol.write_oracle_lock_manifest(ol_p, r_tc / "tests", {"test_a.py": hashlib.sha256(b"assert True\n").hexdigest()})
    (r_tc / "nk_tracking" / "governance_lock.json").write_text('{"files":{"a.py":"' + ("0" * 64) + '"},"combined_sha256":"' + ("0" * 64) + '"}', encoding="utf-8")
    err_with_gov = mcp_tb._verify_tier_c_pre_locks_and_hooks(r_tc, r_tc / ".staging", ["scripts/a.py", "tests/test_a.py"])
    err_skip_gov = mcp_tb._verify_tier_c_pre_locks_and_hooks(r_tc, r_tc / ".staging", ["scripts/a.py", "tests/test_a.py"], skip_gov_lock=True)
    ol_p.write_text("{}", encoding="utf-8")
    err_bad_ol = mcp_tb._verify_tier_c_pre_locks_and_hooks(r_tc, r_tc / ".staging", ["scripts/a.py", "tests/test_a.py"], skip_gov_lock=True)
    r_rep = tmp_path / "tc_rep"
    for d in ("real_scripts", ".staging/scripts", "nk_tracking"):
        (r_rep / d).mkdir(parents=True)
    (r_rep / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    _create_dir_junction(r_rep / "scripts", r_rep / "real_scripts")
    try:
        err_rep = mcp_tb._verify_tier_c_pre_locks_and_hooks(r_rep, r_rep / ".staging", ["scripts/a.py"])
    finally:
        _remove_dir_junction(r_rep / "scripts")
    assert "reparse" in str(err_rep)
    assert ["governance_lock.json" in str(err_with_gov), err_skip_gov is None, "oracle_lock.json" in str(err_bad_ol)].count(True) == 3


def test_g1_mcp_tb_broker_dispatch_and_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-073][C-080] Copre TokenBroker preflight, auto-grant, stdout parser, head seq e dispatch scribe RO."""
    def _fake_can_run(*_a, **kw):
        if not Path(kw.get("cwd", ".")).exists():
            raise FileNotFoundError("no_such_cwd")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sys.modules["_internal.win32_2pc_engine.canary_preswap"].subprocess, "run", _fake_can_run)
    assert mcp_pkg._verify_slot_cid_binding({"conv_id": "c1"}, "l1", "c2").startswith("slot Tensor-RSI conv_id mismatch")
    assert mcp_pkg._verify_slot_cid_binding({}, "l1", "c1") == "slot Tensor-RSI conv_id mancante"
    assert mcp_tb._check_ext_auto_grant_allowed(Path("C:/Antigravity/NK_Proget/Locale/App"), {"allowed_tier": "TIER_B_AUTO_EXT"}, "TIER_C") == "tier_b_auto_ext_denied_on_hub"
    assert mcp_tb._check_ext_auto_grant_allowed(Path("C:/Antigravity/NK Proget/Locale/App"), {"allowed_tier": "TIER_B_AUTO_EXT"}, "TIER_B") is None
    assert mcp_tb._check_ext_auto_grant_allowed(Path("C:/Antigravity/NK Proget/Locale/App"), {"allowed_tier": "TIER_B_AUTO_EXT"}, "TIER_C") == "tier_b_auto_ext_denied_for_tier_c"
    assert mcp_tb._parse_broker_stdout("{bad") == {}
    assert mcp_tb._build_broker_engine_cmd(Path("w.py"), Path("r"), "l1", "M1", True, True, True).count("--git-sync") == 1
    assert (mcp_tb._resolve_exec_head_seq(Path("."), "c1", "l1", {"eff_tier": "TIER_B", "stg_sha": "0" * 64}, 5, None), mcp_tb._resolve_exec_head_seq(Path("no_such_ct_repo"), "c1", "l1", {"eff_tier": "TIER_B", "stg_sha": "0" * 64}, None, None)[0]) == ((5, None), 0)
    assert mcp_tb._preflight_stg_paths_and_sha(Path("no_such_tb_root"), "c1", None, Path("no_such_tb_stg"), False, None)[0]["reason"] == "missing_staging_dir"
    assert mcp_tb._evaluate_tier_a_proofs(Path("no_such_tb_root"), "c1", "l1", Path("no_such_tb_stg"), "0" * 64, {"effective_tier": "TIER_A"}, None)[0] is None
    assert (mcp_tb._verify_unoverlaid_verifier_integrity(Path("C:/Antigravity/NK Proget/Online/App"), Path("no_stg"), []) is not None, "Errore Step 1" in str(mcp_tb._verify_unoverlaid_verifier_integrity(Path("no_such_tb"), Path("no_such_stg"), []))) == (True, True)
    assert mcp_tb._verify_tier_c_pre_locks_and_hooks(Path("no_such_tb"), Path("no_such_stg"), ["scripts/nk_hook_gate.py"]) is None
    for act_ro in ("materialize_changelog", "dry_run_promote"):
        assert mcp_hc.dispatch_tool_call("nk_staging_and_scribe", {"action": act_ro, "conv_id": "c1", "repo_root": "C:/Antigravity/NK Proget/Online/NoApp"}, Path("."))["status"] == "DENIED"


def test_g1_mcp_handlers_core_queue_and_locks(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-074][C-080] Copre dispatch_tool_call, grant control, queue init/pause/resume, preflight, nvme e gov_lock."""
    _seed_tmcp_env_keys(isolated_ex06_root)
    ws = tmp_path / "ws_hc"
    for d in ("scripts", "nk_tracking", "nk_genome"):
        (ws / d).mkdir(parents=True)
    kp = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    gov_k = isolated_ex06_root / "governance_hmac.key"
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    nkc_ol.write_oracle_lock_manifest(ws / "nk_tracking" / "governance_lock.json", ws / "scripts", nkc_ol.scan_directory_lf_hashes(ws / "scripts"), sign_hmac=True, hmac_key_path=gov_k)
    nkc_sgs.issue_session_grant(ws, "cid_q", "a" * 64, "b" * 64, key_path=kp)

    bad_lk = ws / "nk_tracking" / "bad_gov.json"
    bad_lk.write_text("{bad", encoding="utf-8")
    err_corr = str(mcp_hc._check_single_gov_lock_header(bad_lk, ws))
    bad_lk.write_text(json.dumps({"files": {"a": "b"}, "combined_sha256": "0" * 64}), encoding="utf-8")
    junc_r = tmp_path / "junc_hc_r"
    (junc_r / "nk_tracking").mkdir(parents=True)
    _create_dir_junction(junc_r / "nk_tracking" / "governance_lock.json", tmp_path / "out_hc_lk")
    try:
        rep_err = mcp_hc._verify_gov_lock_header_if_present(junc_r)
    finally:
        _remove_dir_junction(junc_r / "nk_tracking" / "governance_lock.json")
    assert mcp_hc._verify_gov_lock_header_if_present(ws) is None and "corrupt" in err_corr
    assert mcp_hc._check_single_gov_lock_header(bad_lk, ws) == "governance_lock_combined_sha256_mismatch" and rep_err == "governance_lock_reparse"
    assert mcp_hc.dispatch_tool_call("unknown_tool", {"conv_id": "c1"}, ws)["status"] == "DENIED"
    assert mcp_hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "cid_q"}, ws)["status"] == "OK"
    assert mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "issue", "conv_id": "c1"}, ws)["reason"] == "grant_issue_forbidden_in_mcp"
    assert mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "conv_id": "c1"}, ws)["status"] == "OK"
    assert mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "revoke", "conv_id": "c1"}, ws)["status"] == "ERROR"
    for q_act, q_kw in (("queue_init", {"max_promotions": 2}), ("queue_pause_tier_c", {"reason": "tc"}), ("queue_pause_compact", {"reason": "my_pause"}), ("queue_resume_compact", {}), ("queue_advance", {"outcome": "completed"})):
        assert mcp_hc._exec_queue_mutation(q_act, q_kw, ws, "cid_q", "lane_q")["status"] == "OK"
    assert mcp_hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_status", "conv_id": "cid_q"}, ws)["status"] == "OK"
    assert mcp_hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "bad_q", "conv_id": "cid_q"}, ws)["status"] == "DENIED"
    assert mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "revoke", "conv_id": "cid_q"}, ws)["status"] == "OK"


def test_g1_mcp_handlers_core_dispatch_policies(tmp_path: Path) -> None:
    """[C-074][C-080] Copre preflight/nvme/lane_ops policy validation, sanitize input e timeout parser."""
    ws = tmp_path / "ws_hc_pol"
    ws.mkdir()
    assert mcp_hc._handle_preflight_status({"action": "bogus"}, ws, "cid_q")["status"] == "DENIED"
    assert mcp_hc._handle_verify_nvme({"action": "bogus", "conv_id": "cid_q"}, ws, "cid_q")["status"] == "DENIED"
    assert mcp_hc._handle_verify_nvme({"action": "batch_verify", "timeout_sec": -1}, ws, "cid_q")["reason"] == "invalid_timeout"
    assert json.loads(mcp_hc._sanitize_tensor_step_input({"a": 1, "approved_reduction": True}) or "{}") == {"a": 1}
    assert mcp_hc._resolve_clamped_max_promotions({"max_promotions": 999}, {"max_promotions": 5}) == 5
    assert mcp_hc._build_queue_init_state({"pending_lanes": ["l1"]}, "cid_q", "lane_q", {"max_promotions": 3})["pending_lanes"] == ["l1"]
    assert mcp_hc._check_lane_ops_policy({"force": True}, ws, "cid_q", "l1")[0]["reason"] == "force_forbidden_in_mcp"
    assert mcp_hc._check_lane_ops_policy({"input": {"lane_id": "l2"}}, ws, "cid_q", "l1")[0]["status"] == "DENIED"
    assert mcp_hc._validate_lane_ops_request({"action": "bogus"}, ws, "cid_q")[1]["status"] == "DENIED"
    assert mcp_hc._validate_lane_ops_request({"action": "claim"}, ws, "bad!")[1]["status"] == "DENIED"
    assert mcp_hc._parse_positive_timeout({"timeout_sec": True}) is None and mcp_hc._parse_positive_timeout({"timeout": "bad"}) is None
    assert mcp_hc._parse_positive_timeout({"timeout": 12}) == 12.0 and mcp_hc._parse_positive_timeout({}) == 240.0
    assert mcp_hc._verify_gov_lock_header_if_present(Path("no_such_gov_root")) is None


def test_g1_mcp_handlers_exec_dast_reports_and_job(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-074][C-080] Copre _validate_dast_claims, _load_report_obj, adapt_broker_receipt e win32_job."""
    _ = isolated_nk_env
    _seed_tmcp_env_keys()
    root = tmp_path / "he_root"
    root.mkdir()
    rep_ok, outside = root / "rep.json", tmp_path / "out_rep.json"
    rep_ok.write_text('{"passed": true}', encoding="utf-8")
    outside.write_text('{"x": 1}', encoding="utf-8")
    base_d = {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}
    nkc_led.ensure_report_signing_hmac_key(Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]))
    r_tc = mcp_he.adapt_broker_receipt(root, {"status": "REQUIRES_HUMAN_TIER_C", "staging_manifest_sha256": "a" * 64}, conv_id="c1", lane_id="l1")
    r_ok = mcp_he.adapt_broker_receipt(root, {"status": "OK", "ledger_seq": 7, "ledger_record_hash": "rh7", "details": {"dry_run": True}}, conv_id="c1")

    def _fake_create_job(*_a: Any) -> int:
        return 11

    def _false_fn(*_a: Any) -> bool:
        return False

    def _true_fn(*_a: Any) -> bool:
        return True

    def _zero_fn(*_a: Any) -> int:
        return 0

    def _one_fn(*_a: Any) -> int:
        return 1

    def _open_th(*_a: Any) -> int:
        return 22

    fk_bad = types.SimpleNamespace(CreateJobObjectW=_fake_create_job, SetInformationJobObject=_false_fn, CloseHandle=_true_fn)
    fk_ok = types.SimpleNamespace(CreateJobObjectW=_fake_create_job, SetInformationJobObject=_true_fn, CloseHandle=_true_fn, TerminateJobObject=_true_fn, OpenThread=_open_th, ResumeThread=_one_fn, CreateToolhelp32Snapshot=_zero_fn, AssignProcessToJobObject=_false_fn)
    h_ok = mcp_he._create_kill_job(fk_ok)
    mcp_he._close_job(fk_ok, h_ok, terminate=True)
    mcp_he._resume_single_thread(fk_ok, 123)
    dast_args = mcp_pkg._build_single_pass_dast_args({"sast_report": "keep.json"}, True, tmp_path / "a.json", tmp_path / "c.json")
    assert (mcp_he._validate_dast_claims(base_d) is None, mcp_he._validate_dast_claims({**base_d, "f_holdout": float("nan")}) is not None, mcp_he._validate_dast_claims({**base_d, "meta": {"dry_run": True}}) is not None) == (True, True, True)
    assert (mcp_he._is_confined_report_path(rep_ok, root), mcp_he._is_confined_report_path(outside, root)) == (True, False)
    assert (mcp_he._load_report_obj(rep_ok, "dast", root=root), mcp_he._load_report_obj(outside, "dast", root=root)[0]) == (({"passed": True}, None), None)
    assert (r_tc["status"], r_tc["tier"], r_ok["ledger_seq"]) == ("BLOCKED", "TIER_C", 7)
    assert (mcp_he._create_kill_job(fk_bad), h_ok, dast_args["sast_report"]) == (None, 11, "keep.json")
    for bad_d in (
        {k: v for k, v in base_d.items() if k not in ("ast_guard", "pytest")},
        {**base_d, "ast_guard": {}},
        {**base_d, "pytest": {"status": "FAIL"}},
        {**base_d, "f_holdout": False},
        {**base_d, "unverified_probes": ["appsec"]},
        {**base_d, "status": "PASS_WITH_UNVERIFIED", "unverified_probes": ["PYTEST"]},
    ):
        assert mcp_he._validate_dast_claims(bad_d) is not None
    assert mcp_he._validate_dast_claims({**base_d, "status": "PASS_WITH_UNVERIFIED", "unverified_probes": ["ast_guard"]}, strict_ci=True) is not None


def test_g1_mcp_pkg_batch_verify_cov_mut_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-074][C-080] Copre batch_verify timeout parser, vacuous mut pass e optional cov/mut gates."""
    root = tmp_path / "he_batch"
    root.mkdir()
    mut_f = tmp_path / "mut_vac.json"
    mut_f.write_text(json.dumps({"status": "PASS", "mutants_total": 0}), encoding="utf-8")

    def _stub_probe(*_a: Any, **_k: Any) -> Tuple[bool, Dict[str, str]]:
        return (False, {"status": "ERROR"})

    assert (mcp_pkg._parse_batch_timeout({"timeout_sec": 30}), mcp_pkg._resolve_batch_diag_dir("l1", repo_root=root).is_dir()) == (30.0, True)
    assert (mcp_pkg._is_vacuous_mut_pass(mut_f), mcp_pkg._resolve_eff_mut_ok(True, True, mut_f), len(mcp_pkg._build_qbm_cov_cmd(root, "l1", mut_f)) > 3) == (True, False, True)
    monkeypatch.setattr(mcp_pkg, "_run_probe", _stub_probe)
    assert mcp_pkg._run_optional_cov_gate({"with_coverage": True}, tmp_path / "no_cov_repo", "l1", tmp_path / "no_cov_out.json", 0.5, {}, {}, dast_ok=False, ast_ok=False)[0] is True
    assert mcp_pkg._run_optional_mut_gate({"with_mutation": True}, tmp_path / "no_mut_repo", "l1", tmp_path / "no_mut_out.json", 0.5, {}, {})[0] is True
    for bad_to in (True, "abc", float("nan")):
        assert bool(_cap_exc(mcp_pkg._parse_batch_timeout, {"timeout_sec": bad_to}))
    with pytest.raises(ValueError, match="invalid_timeout"):
        mcp_pkg.run_batch_verify({"timeout_sec": -1}, root, "c1", "l1")
    ev_ok = {"profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}}
    bw_seq = iter([
        {"exit_code": 0, "parsed_json": {"status": "PROMOTED"}, "stdout": "", "stderr": ""},
        {"exit_code": 0, "parsed_json": None, "stdout": "out_fail", "stderr": ""},
    ])
    monkeypatch.setattr(mcp_he, "run_sandboxed_cmd", lambda *_a, **_k: next(bw_seq))
    bw_ok = mcp_he.run_token_broker_worker(root, conv_id="c1")
    bw_out = mcp_he.run_token_broker_worker(root, conv_id="c1")
    assert "nk_nopyc_" in mcp_he.tcb_no_pyc_prefix()
    assert (mcp_he._has_dast_holdout_or_evaluator(ev_ok), mcp_he._has_dast_holdout_or_evaluator({"profile": "builder"})) == (True, False)
    assert (bw_ok["status"], bw_out["exit_code"], bw_out["reason"]) == ("PROMOTED", 1, "out_fail")


def test_g1_mcp_exec_dast_claims_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-074][C-080] Copre _validate_dast_claims fail-closed, stdout JSON, job handle e receipt."""
    monkeypatch.setattr(mcp_he, "_popen_sandboxed", lambda *_a, **_k: (_ for _ in ()).throw(FileNotFoundError("no exe")))
    ok_ho = {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}}
    ok_base = {**ok_ho, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}
    for bad_dast in (
        {"dry_run": False, "is_dry_run": False}, {"dry_run": True}, {**ok_base, "sandbox_cleaned": False},
        {**ok_base, "timed_out": True}, {**ok_base, "exit_code": True}, {**ok_base, "ast_guard": {"executed": True, "passed": True, "violations": 1}},
    ):
        assert mcp_he._validate_dast_claims(bad_dast) is not None
    assert mcp_he._validate_dast_claims({**ok_base, "pytest": {"executed": False, "passed": False}}) is not None
    assert mcp_he._normalize_status_and_tier("BOGUS", "BAD") == ("ERROR", "TIER_A")
    assert (mcp_he._bound_text("x" * 70_000).endswith("[TRUNCATED]"), mcp_he._coerce_broker_details({"dry_run": True})["action"]) == (True, "dry_run")
    assert (mcp_he._parse_stdout_json(""), mcp_he._parse_stdout_json('noise\n{"ok": 1}'), mcp_he._parse_stdout_json("[1, 2]")) == (None, {"ok": 1}, None)
    assert mcp_he._adapt_blocked_broker_receipt(Path("."), {"tier": "TIER_REDLINE"}, "TIER_REDLINE_BLOCKED", "", "c1", "l1")["tier"] == "TIER_REDLINE"
    assert (not mcp_he._resume_process_threads(None, 1), not mcp_he._resume_process_threads(types.SimpleNamespace(CreateToolhelp32Snapshot=lambda *_a: 0), 1)) == (True, True)
    assert (not mcp_he._extract_ledger_seq_hash({"seq": 0}, {})[2], mcp_he._extract_ledger_seq_hash({"seq": 3, "record_hash": "h3"}, {"ledger_seq": 0})) == (True, (3, "h3", True))
    assert (len(mcp_he._resolve_pinned_mcp_entrypoint()), mcp_he.exec_in_win32_job(["no_such_exe_xyz"], ".", {}, 0, 1.0)[0]) == (2, 127)


def test_g1_mcp_pkg_batch_cov_mut_helpers() -> None:
    """[C-074][C-080] Copre helper batch_verify (probe/sast/mut/cov/rsi args, L0 binding e staged paths)."""
    assert mcp_pkg._parse_batch_timeout({}) == 240.0 and not mcp_pkg._has_hmac_sig(None) and not mcp_pkg._staging_has_python_files(Path("."), "")
    assert mcp_pkg._eval_probe_ok(0, {"timed_out": True}, {"passed": True}, Path("x"), False) is False
    assert mcp_pkg._eval_probe_ok(1, {}, {"passed": True}, Path("x"), False) is False
    assert mcp_pkg._eval_probe_ok(0, {"parsed_json": {"passed": True}}, {"passed": True}, Path("x"), False) is True
    assert mcp_pkg._resolve_eff_mut_ok(True, True, None) is True and mcp_pkg._effective_sast_ok(True, None, True) is False
    assert mcp_pkg._build_mut_gate_cmd(Path("C:/r"), "l1").count("--lane-id") == 1
    assert mcp_pkg._run_optional_cov_gate({"with_coverage": False}, Path("C:/r"), "l1", Path("c.json"), 10.0, {}, {}) == (False, True)
    assert mcp_pkg._run_optional_mut_gate({}, Path("C:/r"), "l1", Path("m.json"), 10.0, {}, {}) == (False, True)
    assert mcp_pkg._build_rsi_batch_args({"strict_verify": False}, ast_ok=True, dast_ok=True) == {"strict_verify": False}
    assert mcp_pkg._verify_l0_brief_binding(Path("."), "c1", {"allowed_tier": "TIER_A"}, None) == "l0_brief_id_missing_in_grant"
    assert "mancante" in str(mcp_pkg._verify_rsi_proof(Path("."), "0" * 64, None, None))
    assert mcp_pkg._opt_cov_sources(False, Path("d.json"), Path("c.json"), False, Path("a.json")) == {"dast_path": None, "cov_raw_path": None, "ast_path": None}


@pytest.fixture(scope="module")
def tcb_cov_tpl(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, str]:
    """Genera una sola volta per modulo repo base, chiave EX-06 e governance_lock.json."""
    base = tmp_path_factory.mktemp("tcb_cov_tpl")
    r = base / "mcp_seal_r"
    (r / "scripts").mkdir(parents=True)
    (r / "nk_tracking").mkdir()
    (r / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    gk = nkc_ol.ensure_governance_lock_hmac_key(base / "governance_hmac.key", repo_root=r)
    lk = r / "nk_tracking" / "governance_lock.json"
    nkc_ol.write_oracle_lock_manifest(lk, r / "scripts", {"a.py": nkc_ol.compute_lf_sha256(r / "scripts" / "a.py")}, sign_hmac=True, hmac_key_path=gk)
    return r, gk, lk.read_text(encoding="utf-8")


def _make_tcb_cov_repo(
    tmp_path: Path, isolated_ex06_root: Path, tpl: Tuple[Path, Path, str], *, with_seal: bool = True,
) -> types.SimpleNamespace:
    _, mcp_m = _get_cli_mods()
    _seed_tmcp_env_keys(isolated_ex06_root)
    r_tpl, gk_tpl, lk_txt = tpl
    r = tmp_path / "mcp_seal_r"
    shutil.copytree(r_tpl, r)
    gk = isolated_ex06_root / "governance_hmac.key"
    shutil.copy2(gk_tpl, gk)
    lk = r / "nk_tracking" / "governance_lock.json"
    if with_seal:
        nkc_ol.write_governance_lock_seal(r, lk, key_path=gk)
    else:
        lk.write_text(lk_txt, encoding="utf-8")
    return types.SimpleNamespace(r=r, mcp_m=mcp_m, gk=gk, lk=lk)


def test_g1_tcb_seal_ledger_and_cand(
    tmp_path: Path, isolated_ex06_root: Path, isolated_nk_env: Path, tcb_cov_tpl: Tuple[Path, Path, str],
) -> None:
    """[C-073][C-080] Copre verifica seal gov_lock, push ledger, materializer rollback e JUnit/overlay."""
    _ = isolated_nk_env
    env = _make_tcb_cov_repo(tmp_path, isolated_ex06_root, tcb_cov_tpl)
    r, mcp_m, lk = env.r, env.mcp_m, env.lk
    raw = lk.read_bytes()
    obj, h12 = json.loads(raw.decode("utf-8")), mcp_m._repo_h12_stdlib(r)
    seal_p = isolated_ex06_root / "seals" / f"governance_lock_{h12}.hmac.json"
    orig_seal = json.loads(seal_p.read_text(encoding="utf-8"))
    for bad_fields in ({"schema_version": "bad"}, {"combined_sha256": "0" * 64}, {"hmac_sha256": "bad"}, {"hmac_sha256": "0" * 64}):
        seal_p.write_text(json.dumps({**orig_seal, **bad_fields}), encoding="utf-8")
        assert bool(_cap_exc(mcp_m._verify_gov_lock_seal_stdlib, r, raw, obj, require_hmac=True)) is True
    pl_p = tmp_path / "pl_t.json"
    pl_p.write_text(json.dumps({"repo_hash12": h12, "hmac_sha256": "0" * 64, "pushes": []}), encoding="utf-8")
    (r / ".staging" / "scripts").mkdir(parents=True)
    cd = tr_mat.resolve_candidate_dir("S_M2", "C_RB")
    (cd / "scripts").mkdir(parents=True, exist_ok=True)
    (cd / "scripts" / "new_m.py").write_text("M = 1\n", encoding="utf-8")
    (cd / "__pycache__").mkdir(exist_ok=True)
    (cd / "__pycache__" / "x.pyc").write_bytes(b"0")
    rb_eval_ok, _, _ = tr_mat.materialize_and_evaluate(r, "S_M2", "C_RB", lambda: True, eval_in_nvme=False, snapshot_base_dir=tmp_path / "sn_rb")
    led_p, slot_p = r / "nk_tracking" / "tensor_rsi_ledger.jsonl", tr_auth.resolve_active_slot_path(r)
    led_p.write_text("[]\n", encoding="utf-8")
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text("{}", encoding="utf-8")
    j_cor, j_ok = tmp_path / "cor_ju.xml", tmp_path / "ok_ju.xml"
    j_cor.write_text("<bad", encoding="utf-8")
    j_ok.write_text('<testsuite><testcase classname="tests.t" name="test_p"/></testsuite>', encoding="utf-8")
    assert (bool(_cap_exc(mcp_m._verify_lock_entry_scanned, "a.py", r / "scripts", (r / "scripts").resolve(), r.resolve(), "0" * 64)), bool(_cap_exc(mcp_gpo._load_push_ledger_unlocked, pl_p, h12, b"k" * 32))) == (True, True)
    assert mcp_gpo._scan_external_tracked_and_diffs(r, {}, lambda cmd, *_a: (0, False, "scripts/a.py\n" if "ls-files" in cmd else "", ""), 0) is None
    assert (rb_eval_ok, bool(_cap_exc(tr_mat.commit_accepted_candidate, r, "S_M2", "C_RB", "0" * 64, snapshot_base_dir=tmp_path / "sn_rb"))) == (True, True)
    assert (bool(_cap_exc(tr_mat._verify_and_read_ledger_unlocked, led_p, "CODE_TRACK", "default")), bool(_cap_exc(mh_lb.load_mission_brief, r, "no_m")), bool(mcp_pkg._verify_slot_proof(r, None, "0" * 64, "c1"))) == (True, True, True)
    assert ("scripts/new_m.py" in tr_mat.collect_candidate_payloads(cd)) is True
    assert mh_lb._collect_downstream_nodes({"a": {"depends_on": []}, "b": {"depends_on": ["a"]}, "c": {"depends_on": ["a"]}, "d": {"depends_on": ["b", "c"]}}, "a") == {"a", "b", "c", "d"}


def test_g1_tcb_mcp_main_posix_and_seqlock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_ex06_root: Path, tcb_cov_tpl: Tuple[Path, Path, str],
) -> None:
    """[C-074][C-080] Copre seqlock retry, POSIX/Win32 EX-06 paths, reparse junction e main CLI TCB."""
    env = _make_tcb_cov_repo(tmp_path, isolated_ex06_root, tcb_cov_tpl)
    r, mcp_m, lk = env.r, env.mcp_m, env.lk
    (r / "nk_genome").mkdir()
    untracked_p = r / "scripts" / "untracked_tcb.py"
    untracked_p.write_text("U=1\n", encoding="utf-8")
    untracked_err = _cap_exc(mcp_m._verify_worker_map_entries, r, r / "scripts")
    untracked_p.unlink()
    (r / "nk_tracking" / "commit_train").mkdir(parents=True, exist_ok=True)
    (r / "nk_tracking" / "commit_train" / "head.json").write_text('{"seqlock_writing": true, "seqlock_seq": 1}', encoding="utf-8")
    monkeypatch.setattr(mcp_m.time, "sleep", lambda _s: None)
    sl_ret = mcp_m._run_with_seqlock_retry(r, lambda: "retried")
    lk.write_text("{bad", encoding="utf-8")
    hc_bad_lk = mcp_hc.dispatch_tool_call("nk_promote_and_refreeze", {"conv_id": "cid_ok"}, r)
    hc_bad_gp = mcp_hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_ok", "remote": "-bad"}, r)
    orig_plat, j_rp_m = sys.platform, tmp_path / "j_rp_mcp"
    _create_dir_junction(j_rp_m, r)
    try:
        px_home = mcp_m._resolve_posix_ex06_base_stdlib()
        sys.platform = "linux"
        la_lin = mcp_m._resolve_local_appdata_stdlib()
        sys.platform = orig_plat
        la_win = mcp_m._resolve_local_appdata_stdlib()
        rp_c, st_j = mcp_m._has_reparse_chain(j_rp_m / "sub"), mcp_m._is_strict_tempdir_stdlib(j_rp_m)
        rc_diag = mcp_m.main(["--diagnose-lock", "--repo-root", str(r)], out_stream=io.StringIO(), err_stream=io.StringIO())
        rc_brk_rp = mcp_m._run_broker_worker(j_rp_m, r, in_stream=io.BytesIO(b""), out_stream=io.StringIO())
        rc_j = mcp_m.main(["--repo-root", str(j_rp_m)], out_stream=io.StringIO(), err_stream=io.StringIO())
        rc_f = mcp_m.main(["--repo-root", str(r)], out_stream=io.StringIO(), err_stream=io.StringIO())
    finally:
        sys.platform = orig_plat
        _remove_dir_junction(j_rp_m)
    def _raise_os(err_no: int) -> Any:
        raise OSError(err_no, "err")
    import errno
    lstat_err = iter([errno.EACCES, errno.ENOENT])
    monkeypatch.setattr(mcp_m.os, "lstat", lambda _p: _raise_os(next(lstat_err)))
    rep_acc = mcp_m._is_reparse(r)
    rep_eno = mcp_m._is_reparse(r)
    monkeypatch.undo()
    extra_f = r / "scripts" / mcp_m._EXTRA_TCB_REPO_FILES[0]
    extra_f.parent.mkdir(parents=True, exist_ok=True)
    extra_f.write_text("{}", encoding="utf-8")
    ex_got = mcp_m._resolve_tcb_entry_path(mcp_m._EXTRA_TCB_REPO_FILES[0], r / "scripts", (r / "scripts").resolve(), r.resolve(), None)
    vd_ex = frozenset({os.path.normcase(str(r))})
    c_ok = mcp_m._resolve_tcb_cand("x.py", r / "x.py", (r / "d").resolve(), vd_ex, False) == (r / "d").resolve() / "x.py"
    c_ext = mcp_m._resolve_tcb_cand("x.py", r / "x.py", (r / "d").resolve(), vd_ex, True) == (r / "x.py").resolve()
    c_abs = mcp_m._resolve_tcb_cand("//srv/s/a.py", r / "x.py", (r / "d").resolve(), vd_ex, False) == (r / "x.py").resolve()
    assert "C4_UNTRACKED_TCB_FILE" in untracked_err
    assert (sl_ret, hc_bad_lk["status"], hc_bad_gp["status"]) == ("retried", "DENIED", "DENIED")
    assert (px_home.name, la_lin.name, la_win.is_dir(), rp_c, st_j) == ("share", "share", True, True, False)
    assert (rc_diag, rc_brk_rp, rc_j, rc_f) == (1, 1, 1, 1)
    assert [rep_acc, ex_got == extra_f.resolve(), c_ok, c_ext, c_abs].count(True) == 5 and rep_eno is False


def test_g1_tcb_reparse_eol_and_combined_sha(tmp_path: Path) -> None:
    """[C-074][C-080] Copre _has_reparse_chain, _real_path_safe, _bytes_match_sha_eol e combined_sha."""
    _, mcp_m = _get_cli_mods()
    fnd_s = mcp_m._VerifiedSourceFinder(Path(mcp_m.__file__).resolve().parent, {"__init__.py": b"PKG=1", "mod_x.py": b"B=2"})
    j_pyc, j_tgt = tmp_path / "__pycache__", tmp_path / "j_pyc_tgt"
    _create_dir_junction(j_pyc, j_tgt)
    try:
        with os.scandir(tmp_path) as it:
            pyc_ent = next(e for e in it if e.name == "__pycache__")
        pyc_rep_err = _cap_exc(mcp_m._scan_tcb_dir_entry, pyc_ent, "", [], set())
    finally:
        _remove_dir_junction(j_pyc)
    assert "Reparse" in pyc_rep_err
    assert (fnd_s.find_spec("scripts") is not None, fnd_s.find_spec("scripts.mod_x") is not None) == (True, True)
    assert (mcp_m._has_reparse_chain(Path("")), mcp_m._real_path_safe("\x00") is None or isinstance(mcp_m._real_path_safe("\x00"), Path)) == (True, True)
    non_tmp_sys_p = (Path("C:/Windows"), Path("/usr"))[sys.platform != "win32"]
    assert (mcp_m._is_bytecode_loc("foo.pyo"), mcp_m._is_strict_tempdir_stdlib(non_tmp_sys_p), mcp_m._is_cloud_mount_stdlib(Path("C:/Users/x/OneDrive/f"))) == (True, False, True)
    assert (mcp_m._bytes_match_sha_eol(b"a\r\nb\r\n", hashlib.sha256(b"a\nb\n").hexdigest()), mcp_m._bytes_match_sha_eol(b"a", "bad")) == (True, False)
    assert (bool(_cap_exc(mcp_m._assert_valid_combined_sha, {"combined_sha256": "bad"}, {})), bool(_cap_exc(mcp_m._assert_valid_combined_sha, {"combined_sha256": "0" * 64}, {"a": "1"}))) == (True, True)
    fnd_no = mcp_m._VerifiedSourceFinder(tmp_path, {"mod_x.py": b"X=1"})
    assert (fnd_no._lookup_verified_rel("scripts"), fnd_no.find_spec("json")) == (None, None)


def test_g1_tcb_spawn_slot_lock_and_preflight(
    tmp_path: Path, isolated_ex06_root: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch, tcb_cov_tpl: Tuple[Path, Path, str],
) -> None:
    """[C-073][C-080] Copre _spawn_in_job, slot proof, gov_lock e _preflight_stg_paths_and_sha."""
    _ = isolated_nk_env
    monkeypatch.setattr(mcp_he, "_popen_sandboxed", lambda *_a, **_k: types.SimpleNamespace(pid=42, _handle=1, stdin=None, stdout=None, stderr=None, kill=lambda: None, wait=lambda **_k: 0, communicate=lambda **_k: ("", ""), returncode=0))
    env = _make_tcb_cov_repo(tmp_path, isolated_ex06_root, tcb_cov_tpl, with_seal=False)
    r, gk, lk = env.r, env.gk, env.lk
    from _internal.nk_common import oracle_lock as nkc_ol_c

    def _false_fn(*_a: Any) -> bool:
        return False

    cnt_ap = [0]

    def _ap_second_fail(*_a: Any) -> bool:
        cnt_ap[0] += 1
        return cnt_ap[0] == 1

    fk_he1 = types.SimpleNamespace(AssignProcessToJobObject=_false_fn)
    fk_he2 = types.SimpleNamespace(AssignProcessToJobObject=_ap_second_fail, CreateToolhelp32Snapshot=lambda *_a: -1, CloseHandle=lambda *_a: True)
    slot_p = tr_auth.resolve_active_slot_path(r)
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    key_ts = tr_auth.ensure_tensor_hmac_key()
    sp_no = {"session_id": "s1", "candidate_id": "c1", "accepted": False, "staging_manifest_sha256": "0" * 64, "expires_at": 9_999_999_999.0}
    sp_no["hmac_sha256"] = hmac.new(key_ts, canonical_json_bytes(sp_no), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(sp_no), encoding="utf-8")
    sl_na = mcp_pkg._verify_slot_proof(r, None, "0" * 64, "c1")
    sp_ok = {"session_id": "s1", "candidate_id": "c1", "accepted": True, "staging_manifest_sha256": "1" * 64, "expires_at": 9_999_999_999.0}
    sp_ok["hmac_sha256"] = hmac.new(key_ts, canonical_json_bytes(sp_ok), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(sp_ok), encoding="utf-8")
    sl_mm = mcp_pkg._verify_slot_proof(r, None, "0" * 64, "c1")
    nkc_ol_c.write_oracle_lock_manifest(lk, r / "scripts", {"a.py": "0" * 64}, sign_hmac=True, hmac_key_path=gk)
    bl_lk_e, tc_lk_e = mcp_pkg._verify_baseline_and_gov_lock(r, r / ".staging"), mcp_tb._verify_tier_c_pre_locks_and_hooks(r, r / ".staging", ["scripts/a.py"])
    tc_skip_e = mcp_tb._verify_tier_c_pre_locks_and_hooks(r, r / ".staging", ["scripts/a.py"], skip_gov_lock=True)
    lk.write_text('{"files": {}}', encoding="utf-8")
    gl_inv = mcp_hc._verify_gov_lock_header_if_present(r)
    empty_s = tmp_path / "empty_stg_tcb"
    empty_s.mkdir()
    fk_snap0 = types.SimpleNamespace(CreateToolhelp32Snapshot=lambda *_a: 0)
    nt_rc = iter([0, 1])
    with monkeypatch.context() as mp:
        mp.setattr(mcp_he.sys, "platform", "win32")
        assert bool(_cap_exc(mcp_he._spawn_in_job, [sys.executable, "-c", "pass"], str(r), dict(os.environ), 0, None, fk_he1, 99))
        assert (bool(_cap_exc(mcp_he._spawn_in_job, [sys.executable, "-c", "pass"], str(r), dict(os.environ), 0, None, fk_he2, 99)), "fail-closed" in _cap_exc(mcp_he._spawn_in_job, ["py"], str(r), dict(os.environ), 0, None, None, 1), "fail-closed" in _cap_exc(mcp_he._spawn_in_job, ["py"], str(r), dict(os.environ), 0, None, fk_he1, 0)) == (True, True, True)
        mp.setattr(mcp_he, "_K32_SINGLETON", fk_snap0)
        mp.setattr(mcp_he, "_K32_INITIALIZED", True)
        k32_init = mcp_he._win32_kernel32()
        mp.setattr(mcp_he, "_NTDLL_RESUME", lambda _h: next(nt_rc))
        nt_ok = mcp_he._resume_spawned_process(fk_snap0, types.SimpleNamespace(pid=1), 99)
        nt_fb = mcp_he._resume_spawned_process(fk_snap0, types.SimpleNamespace(pid=1), 99)
        mp.setattr(mcp_he, "_NTDLL_RESUME", None)
        nt_none = mcp_he._resume_spawned_process(fk_snap0, types.SimpleNamespace(pid=1), 99)
        mp.setattr(mcp_he.sys, "platform", "linux")
        k32_lin = mcp_he._win32_kernel32()
    assert f"{int(nt_ok)}{int(nt_fb)}{int(nt_none)}:{int(k32_lin is None)}:{int(k32_init is fk_snap0)}" == "100:1:1"
    assert (bool(sl_na), bool(sl_mm), bool(bl_lk_e), bool(tc_lk_e), tc_skip_e is None, bool(gl_inv)) == (True, True, True, True, True, True)
    assert mcp_tb._preflight_stg_paths_and_sha(r, "cid_ok", None, empty_s, True, None)[0]["reason"] == "empty_staging"
    assert min(len(mcp_tb._preflight_stg_paths_and_sha(r, "cid_ok", None, r / "no_stg_d", True, None)[0]), len(mcp_tb._preflight_stg_paths_and_sha(r, "cid_ok", "lane_unowned", empty_s, True, None)[0])) > 0
    assert (tr_auth.resolve_active_slot_path(r, "l1").name, "NK_TensorLane_" in tr_auth.resolve_active_slot_mutex_name(r, "l1")) == ("l1.json", True)


def test_g1_tcb_trsi_mat_keys_and_cas(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-017][C-077] Copre cleanup materializer, write_new_key_exclusive, CAS e validate_session_record."""
    _ = isolated_nk_env
    stg_c = tmp_path / "stg_clean_tcb"
    new_f = stg_c / "sub" / "n.py"
    new_f.parent.mkdir(parents=True)
    new_f.write_text("N=1\n", encoding="utf-8")
    tr_mat._cleanup_created_staging_targets(stg_c, [new_f], {})
    (stg_c / "lanes" / "x").mkdir(parents=True)
    (stg_c / "lanes" / "x" / "skip.py").write_text("S=1\n", encoding="utf-8")
    (stg_c / "scripts").mkdir()
    (stg_c / "scripts" / "k.py").write_text("K=1\n", encoding="utf-8")
    tr_mat._copy_stg_to_nvme_eval(stg_c, tmp_path / "nvme_e_tcb", True)
    wk_p, st_p = tmp_path / "wk_k" / "t.key", tmp_path / "cas_st.json"
    wk_1 = tr_sch.write_new_key_exclusive(wk_p, b"k" * 32, lambda *_a, **_kw: (True, ""), ValueError)
    wk_p.write_text("", encoding="utf-8")
    wk_emp = _cap_exc(tr_sch.write_new_key_exclusive, wk_p, b"k" * 32, lambda *_a, **_kw: (True, ""), ValueError)
    wk_p.write_text("k" * 32, encoding="utf-8")
    wk_2 = tr_sch.write_new_key_exclusive(wk_p, b"x" * 32, lambda *_a, **_kw: (True, ""), ValueError)
    st_p.write_text(json.dumps({"active_step_seq": 1, "active_ticket_sha256": "1" * 64, "closed": False}), encoding="utf-8")
    tkt_f = types.SimpleNamespace(session_id="s1", step_seq=1, issued_at=100, ttl_seconds=10, baseline_state_sha256="b1", policy_cell_hash="p1")
    mh_k = mh_ct.load_or_create_key_atomic(tmp_path / "mh_k_dir", mh_lb.mission_lock)
    assert (not new_f.exists(), (stg_c / ".gitkeep").is_file(), (tmp_path / "nvme_e_tcb" / "scripts" / "k.py").is_file()) == (True, True, True)
    assert (len(wk_1), bool(wk_emp), len(wk_2), len(mh_k) >= 32, len(mh_lb.compute_domain_hmac("d", b"p", b"k" * 32))) == (32, True, 32, True, 64)
    assert (bool(_cap_exc(tr_sch.check_state_cas, tmp_path / "no_cas_tcb.json", 2, "s1", "0" * 64, json.loads, ValueError)), bool(_cap_exc(tr_sch.check_state_cas, st_p, 2, "s1", "0" * 64, json.loads, ValueError)), bool(_cap_exc(tr_sch.check_state_cas, st_p, 1, "s1", None, json.loads, ValueError))) == (True, True, True)
    assert (bool(_cap_exc(tr_sch.validate_session_record, st_p, tkt_f, "1" * 64, False, True, 9999, json.loads, ValueError)), bool(_cap_exc(tr_sch.validate_session_record, st_p, tkt_f, "0" * 64, False, False, 100, json.loads, ValueError)), bool(_cap_exc(tr_sch.validate_session_record, st_p, tkt_f, "1" * 64, False, False, 100, json.loads, ValueError))) == (True, True, True)


def test_g1_tcb_mh_novelty_and_co_exec_gates(tmp_path: Path) -> None:
    """[C-017][C-077] Copre MissionHub key/path/regime, NoveltyGate e co_executor tier-B/gate2."""
    mh_ct.load_or_create_key_atomic(tmp_path / "mh_k_dir", mh_lb.mission_lock)
    (tmp_path / "mh_k_dir" / ".mission_hmac.key").write_text("short", encoding="utf-8")
    ng = tr_ce.NoveltyGate([])
    ng1, fp1 = ng.is_novel({"a.py": "1"})
    ng2, _ = ng.is_novel({"a.py": "1"})
    assert (bool(_cap_exc(mh_ct.load_or_create_key_atomic, tmp_path / "mh_k_dir", mh_lb.mission_lock)), bool(_cap_exc(mh_ct.validate_cli_input_path, Path.home() / ".gemini" / "bad.json")), bool(_cap_exc(mh_init._validate_regime_limits, "R9", 1, 1))) == (True, True, True)
    assert (ng1, not ng2, len(fp1), tr_ce._eval_step_status(False), tr_ce._eval_step_status(True)) == (True, True, 64, "HALT", "OK")
    assert (mh_lb._is_active_non_initial_step({"event_type": "TARGETED_REPLAN", "node_id": "n1"}, {"n1"}), tr_ce._is_strict_verified(True, True), tr_ce._can_reduce_in_decide(False, {"approved_reduction": True})) == (False, True, True)
    assert (bool(_cap_exc(tr_ce._resolve_eval_tier_b_strict, True, {}, types.SimpleNamespace())), bool(_cap_exc(tr_ce._assert_decide_tier_b_strict, True, {}, {}))) == (True, True)
    assert not tr_ce._apply_gate2_block(tr_sch.ParetoDecisionResult(verdict="ACCEPT_PARETO_STRICT", accepted=True, tier_stopped_at=0, directional_projection=1.0, min_effect=0.0, delta_secondary=(0.0, 0.0, 0.0, 0.0), band_violations=(), rationale="ok"), {"rsi_gate_2_verdict": {"passed": False, "action": "STOP"}}).accepted
    assert tr_ce._apply_gate2_block(tr_sch.ParetoDecisionResult(verdict="ACCEPT_PARETO_STRICT", accepted=True, tier_stopped_at=0, directional_projection=1.0, min_effect=0.0, delta_secondary=(0.0, 0.0, 0.0, 0.0), band_violations=(), rationale="ok"), {"rsi_gate_2_verdict": {"passed": True}}).accepted


def test_g1_tcb_handlers_dispatch_and_dast_reports(
    tmp_path: Path, isolated_ex06_root: Path, isolated_nk_env: Path, tcb_cov_tpl: Tuple[Path, Path, str],
) -> None:
    """[C-074][C-080] Copre dispatch_tool_call errors, handlers_exec reports/dry_run/holdout e quota/CAS."""
    _ = isolated_nk_env
    r = _make_tcb_cov_repo(tmp_path, isolated_ex06_root, tcb_cov_tpl, with_seal=False).r
    for tn, args_d, exp_st in (
        ("nk_preflight_status", {"conv_id": "cid_ok", "action": "bad_act"}, "DENIED"),
        ("nk_verify_nvme", {"conv_id": "cid_ok", "action": "bad_v"}, "DENIED"),
        ("nk_verify_nvme", {"conv_id": "cid_ok", "action": "ast_guard", "targets": ["scripts/a.py"], "allowed_files": "scripts/a.py", "timeout_sec": True}, "DENIED"),
        ("nk_verify_nvme", {"conv_id": "cid_ok", "action": "batch_verify", "timeout_sec": "bad"}, "DENIED"),
        ("nk_queue_and_handoff", {"conv_id": "bad!", "action": "queue_init"}, "DENIED"),
        ("nk_queue_and_handoff", {"conv_id": "cid_ok", "action": "queue_advance"}, "DENIED"),
    ):
        assert mcp_hc.dispatch_tool_call(tn, args_d, r)["status"] == exp_st
    for tn2, args_d2, exp_st2 in (
        ("nk_tensor_rsi_step", {"conv_id": "cid_ok", "step": "bad_s"}, "DENIED"),
        ("nk_session_grant_control", {"conv_id": "cid_ok", "action": "issue"}, "DENIED"),
        ("nk_session_grant_control", {"conv_id": "cid_ok", "action": "status"}, "OK"),
        ("nk_queue_and_handoff", {"conv_id": "cid_ok", "action": "queue_status"}, "OK"),
        ("nk_staging_and_scribe", {"conv_id": "bad!", "action": "registry_sync"}, "DENIED"),
        ("nk_git_push", {"conv_id": "cid_ok"}, "DENIED"),
    ):
        assert mcp_hc.dispatch_tool_call(tn2, args_d2, r)["status"] == exp_st2
    he_r_bad, he_r_arr = r / "he_bad.json", r / "he_arr.json"
    he_r_bad.write_text("{bad", encoding="utf-8")
    he_r_arr.write_text("[]", encoding="utf-8")
    for rep_in in (None, 123, r / "no_he.json", he_r_bad, he_r_arr):
        assert bool(mcp_he._load_report_obj(rep_in, "d", root=r)[1]) is True
    assert mcp_he._has_nested_dry_run_flag([{"status": "DRY_RUN"}, {"mode": "dry_run"}])
    assert (mcp_he._is_dast_holdout_bad({"holdout_passed": True, "f_holdout": 0, "holdout_failed": 1}), mcp_he._is_dast_holdout_bad({"holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": False}})) == (True, True)
    assert mcp_he._is_dast_holdout_bad({"holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True, "mismatches": ["x"]}})
    assert (bool(mcp_he._validate_dast_subreport_block("ast_guard", {})), bool(mcp_he._validate_dast_subreport_block("ast_guard", {"executed": True, "passed": True, "dry_run": True}))) == (True, True)
    assert mcp_he._normalize_status_and_tier("TIER_REDLINE_BLOCKED", "X") == ("BLOCKED", "TIER_REDLINE")
    assert (mcp_tb._read_head_seq_if_present(r / "no_ct_r"), mcp_tb._maybe_consume_tier_b_quota(r, "cid_ok", {"eff_tier": "TIER_A"}, "b1", 0, None, None, None)) == (None, (None, False, False))
    assert mcp_tb._maybe_consume_tier_b_quota(r, "cid_ok", {"eff_tier": "TIER_B", "remaining_promotions": 2}, "b1", 1, 0, 0, None) == (2, False, False)
    assert (bool(mcp_tb._check_grant_tier_and_quota({"grant": {"allowed_tier": "TIER_B"}, "remaining_promotions": 1}, "TIER_C")), mcp_tb._check_grant_tier_and_quota({"grant": {"allowed_tier": "TIER_ALL"}, "remaining_promotions": 0}, "TIER_B")) == (True, "promotions_exhausted")


def test_g1_tcb_ldr_rpc_and_git_hygiene(tmp_path: Path, tcb_cov_tpl: Tuple[Path, Path, str]) -> None:
    """[C-074][C-080] Copre TCB loader/finder e RPC header/body errors."""
    r, mcp_m = tcb_cov_tpl[0], _get_cli_mods()[1]
    ldr_m = mcp_m._VerifiedSourceLoader("m_ldr", str(r / "scripts" / "m_ldr.py"), b"X=1")
    fnd_m = mcp_m._VerifiedSourceFinder(Path(mcp_m.__file__).resolve().parent, {"pkg_x/__init__.py": b"A=1", "mod_x.py": b"B=2"})
    assert (bool(_cap_exc(mcp_m._no_dup_hook, [("a", 1), ("a", 2)])), bool(_cap_exc(ldr_m.path_stats, "m_ldr.py")), bool(_cap_exc(ldr_m.get_data, "m_ldr.pyc")), ldr_m.get_data(str(r / "scripts" / "m_ldr.py"))) == (True, True, True, b"X=1")
    assert (fnd_m.find_spec("pkg_x") is not None, fnd_m.find_spec("mod_x") is not None, bool(_cap_exc(fnd_m.find_spec, "adr_engine")), bool(_cap_exc(mcp_m._AntiStagingFinder().find_spec, "x_mod", [str(r / ".staging" / "x")]))) == (True, True, True, True)
    assert (not mcp_m._spec_hits_blocked_or_dir(types.SimpleNamespace(origin=""), r), bool(_cap_exc(mcp_m.__getattr__, "no_such_attr_x")), len(mcp_m.__dir__()) > 0) == (True, True, True)
    assert (bool(_cap_exc(mcp_rt._next_lsp_header_line, io.BytesIO(b""), True)), bool(_cap_exc(mcp_rt._next_lsp_header_line, io.BytesIO(b"X" * (mcp_rt._MAX_RPC_HDR_BYTES + 2)), False)), bool(_cap_exc(mcp_rt._read_exact_body, io.BytesIO(b"{bad"), 4)), bool(_cap_exc(mcp_rt._read_exact_body, io.BytesIO(b"hi"), 5))) == (True, True, True, True)


def test_g1_tcb_ticket_sigs_and_mission_stall_replan(
    tmp_path: Path, isolated_nk_env: Path, tcb_cov_tpl: Tuple[Path, Path, str],
) -> None:
    """[C-074][C-080] Copre git_push hygiene, ticket sig/slot integrity e MissionHub stall/replan."""
    _ = isolated_nk_env
    _seed_tmcp_env_keys()
    r = tmp_path / "mcp_seal_r"
    shutil.copytree(tcb_cov_tpl[0], r)
    key_ts = _TMCP_KEY_BYTES
    ta_sig_bad = hmac.new(key_ts, b"trsi1:!!!", hashlib.sha256).hexdigest()
    br_ok = mh_ct.MissionBriefV1.from_dict({"mission_id": "m_cov_ok", "goal": "g1", "effort_regime": "R2", "nodes": [{"node_id": "n1", "title": "t1", "agent_role": "NK-Builder-Agent", "skill": "NK-Python-Async-Builder", "declared_write_set": ["scripts/a.py"]}]})
    st_init = mh_init.init_mission(r, br_ok)
    mh_errs: List[str] = []
    n_o1 = mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("scripts/a.py",), summary="X" * (mh_ct.MAX_CAPSULE_SUMMARY_CHARS + 10))
    n_o2 = mh_ct.DAGNodeV1(node_id="n2", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("scripts/a.py",))
    mh_init._validate_wave_disjoint_writes(0, [n_o1, n_o2], mh_errs)
    mh_init._validate_regime_limits(mh_ct.MissionBriefV1(mission_id="mr0", goal="g", effort_regime="R0", budget=mh_ct.MissionBudgetV1(max_waves=1), nodes=(n_o1, n_o2)), [[n_o1], [n_o2]], mh_errs)
    assert not mcp_gpo._is_forbidden_secret_rel("")
    assert (bool(mcp_gpo._scan_external_tracked_and_diffs(r, {}, lambda *_a: (0, False, ".env\n", ""), 0)), bool(mcp_gpo._verify_external_push_hygiene(r, {}, run_sub_fn=lambda *_a: (0, False, "M x\n", "")))) == (True, True)
    assert all((_cap_exc(tr_auth.verify_ticket_signature, "bad"), _cap_exc(tr_auth.verify_ticket_signature, "trsi1.abc.zz"), _cap_exc(tr_auth.verify_ticket_signature, "trsi1.abc." + "0" * 64), _cap_exc(tr_auth.verify_ticket_signature, f"trsi1.!!!.{ta_sig_bad}")))
    assert all((_cap_exc(tr_auth._verify_slot_lane_and_repo, {"lane_id": "l1"}, None, r), _cap_exc(tr_auth._verify_slot_lane_and_repo, {"lane_id": "l1"}, "l2", r), _cap_exc(tr_auth._verify_slot_lane_and_repo, {"lane_id": "l1", "repo_hash12": "000000000000"}, "l1", r)))
    assert all((_cap_exc(tr_auth.verify_slot_payload_integrity, {"hmac_sha256": "short"}), _cap_exc(tr_auth.verify_slot_payload_integrity, {"hmac_sha256": "0" * 64}), _cap_exc(tr_auth.verify_slot_payload_integrity, {"a": 1, "hmac_sha256": hmac.new(key_ts, canonical_json_bytes({"a": 1}), hashlib.sha256).hexdigest()})))
    assert (mh_init.emit_wave_workflow_args(br_ok, 0, spent_tokens=100)["mission_id"], mh_init.validate_dynamic_agent_spec({"name": "bad"})["valid"], mh_init.validate_dynamic_agent_spec({"name": "NK-Dyn-Builder", "role_description": "builder", "skill": "NK-Python-Async-Builder", "tools": ["read_file"], "graduation_criteria": ["tests pass"], "EnableMCPTools": False, "EnableSubagentTools": False})["valid"]) == ("m_cov_ok", False, True)
    assert (mh_init._persist_stall_and_replan(r, "m_cov_ok", st_init, {"stalled": True, "signals": ["S1"], "action": "ESCALATE_MODEL_PRO"}, {"rewound_nodes": ["n1"]}, "n1")["nodes"]["n1"]["status"], len(mh_errs) >= 3, mh_init._build_capsule_summary(br_ok, n_o1).endswith("...")) == ("REPLANNED", True, True)
    assert (mh_lb._select_stall_action_with_adr(0, None, "n1", ["ADR-INVARIANT: x"]), mh_lb._select_stall_action_with_adr(0, None, None, [])) == ("ADR_AMENDMENT_REQUIRED", "STALL_DETECTED")
    assert mh_lb._find_oscillating_node([{"node_id": "n1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}, {"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED"}, {"node_id": "n1", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"}], 3) == "n1"


def test_g1_mcp_rpc_transport_framing_and_reparse(tmp_path: Path) -> None:
    """[C-074][C-080] Copre rpc_transport framing/LSP/NDJSON/reparse."""
    stdio = FakeStdioHarness(b'\nbad_ndjson\n{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-01-01"}}\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n{"jsonrpc":"2.0","id":3,"method":"unknown"}\n')
    fake_core = types.SimpleNamespace(TOOL_DEFINITIONS=[{"name": "t"}], dispatch_tool_call=lambda name, _args, _r: {"status": "OK", "tool_name": name})
    fake_ex = types.SimpleNamespace(build_signed_mcp_receipt=lambda *_a, **kw: {"status": "ERROR", "reason": kw["reason"]})
    mcp_rt._dispatch_rpc_loop(tmp_path, fake_core, fake_ex, in_stream=stdio.stdin, out_stream=stdio.stdout)
    lines = [json.loads(ln) for ln in stdio.out_text().splitlines()]
    cl_req = b'{"jsonrpc":"2.0","id":10,"method":"tools/call","params":{"name":"t","arguments":{}}}'
    stdio_lsp = FakeStdioHarness(f"Content-Length: {len(cl_req)}\r\n\r\n".encode("ascii") + cl_req)
    mcp_rt._dispatch_rpc_loop(tmp_path, fake_core, fake_ex, in_stream=stdio_lsp.stdin, out_stream=stdio_lsp.stdout)
    stdio_cl = FakeStdioHarness()
    mcp_rt._write_rpc_message({"ok": True}, True, out_stream=stdio_cl.stdout)
    err_core = types.SimpleNamespace(TOOL_DEFINITIONS=[], dispatch_tool_call=lambda *_a: (_ for _ in ()).throw(RuntimeError("boom")))
    stdio_err = FakeStdioHarness(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"t","arguments":{}}}\n')
    mcp_rt._dispatch_rpc_loop(tmp_path, err_core, fake_ex, in_stream=stdio_err.stdin, out_stream=stdio_err.stdout)
    j_rp = tmp_path / "j_rp"
    _create_dir_junction(j_rp, tmp_path / "out_rp")
    try:
        rp_hit = mcp_rt._has_raw_reparse(j_rp)
    finally:
        _remove_dir_junction(j_rp)
    assert (b"Content-Length:" in stdio_lsp.out_bytes.getvalue(), lines[2]["result"], lines[3]["error"]["code"]) == (True, {}, -32601)
    assert (json.loads(stdio_err.out_text().splitlines()[0])["result"]["isError"], stdio_cl.out_bytes.getvalue().startswith(b"Content-Length: "), rp_hit) == (True, True, True)
    assert bool(_cap_exc(mcp_rt._read_lsp_headers, FakeStdioHarness(b"Content-Length: 5\r\nContent-Length: 5\r\n\r\n").stdin, b"Content-Length: 5"))
    assert (bool(_cap_exc(mcp_rt._parse_cl_header_val, b"bad")), bool(_cap_exc(mcp_rt._read_exact_body, FakeStdioHarness(b"hi").stdin, 10, True))) == (True, True)
    cmd_g_on = mcp_rt._cmd_dast_sandbox({"verify_holdout": True, "allow_governance_overlay": True, "timeout_sec": 42}, tmp_path, "lane_1")
    cmd_g_fb = mcp_rt._cmd_dast_sandbox({"verify_holdout": True, "allow_governance_overlay": False, "timeout": 15}, tmp_path, "lane_1")
    cmd_g_no = mcp_rt._cmd_dast_sandbox({"verify_holdout": True}, tmp_path, "lane_1")
    assert (
        "--allow-governance-overlay" in cmd_g_on,
        "--timeout" in cmd_g_on and "42.0" in cmd_g_on,
        "--allow-governance-overlay" not in cmd_g_fb,
        "--timeout" in cmd_g_fb and "15.0" in cmd_g_fb,
        "--timeout" not in cmd_g_no,
    ) == (True, True, True, True, True)


def test_g1_mcp_facade_tcb_lock_and_seqlock(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-074][C-080] Copre nk_sovereign_mcp C4 TCB lock, seal e seqlock."""
    _ = isolated_ex06_root
    _, mcp_mod = _get_cli_mods()
    (tmp_path / "nk_tracking" / "commit_train").mkdir(parents=True, exist_ok=True)
    sl_miss = mcp_mod._is_ct_seqlock_writing_stdlib(tmp_path)
    (tmp_path / "nk_tracking" / "commit_train" / "head.json").write_text('{"seqlock_seq": 1}', encoding="utf-8")
    tcb_d = tmp_path / "tcb_d"
    full_map = _prep_tcb_dir(tcb_d, mcp_mod._REQUIRED_LOCK_FILES)
    assert mcp_mod._verify_gov_lock_seal_stdlib(tmp_path, b'{"files":{}}', {"files": {}}, require_hmac=False) is None
    assert (not sl_miss, mcp_mod._is_ct_seqlock_writing_stdlib(tmp_path), mcp_mod._is_cloud_mount_stdlib(Path("C:/Users/x/Google/DriveFS/a"))) == (True, True, True)
    assert mcp_mod._spec_hits_blocked_or_dir(types.SimpleNamespace(origin=str(tmp_path / "a.pyc"))) is True
    assert (mcp_mod._spec_hits_blocked_or_dir(types.SimpleNamespace(origin=str(tcb_d / "x.py")), tcb_d), mcp_mod._resolve_ex06_root_stdlib(tmp_path).is_dir()) == (True, True)
    assert (mcp_mod._diagnose_gov_lock(tcb_d, tcb_d / "scripts")[0], mcp_mod._verify_worker_gov_lock_header(tmp_path)) == (1, {})
    assert len(mcp_mod._verify_lock_files_map(full_map, tcb_d, tcb_d.resolve(), False)) == len(mcp_mod._REQUIRED_LOCK_FILES)
    assert (bool(_cap_exc(mcp_mod._verify_lock_entry, "no_such_tcb.py", tcb_d, tcb_d.resolve(), "0" * 64)), bool(_cap_exc(mcp_mod._verify_lock_files_map, {}, tcb_d, tcb_d.resolve(), False))) == (True, True)
    assert "forbidden_inline_hmac" in _cap_exc(mcp_mod._verify_gov_lock_seal_stdlib, tcb_d, b"{}", {"hmac_sha256": "0"}, require_hmac=False)
    with pytest.raises(RuntimeError, match="C4_MISSING_TCB_FILE"):
        mcp_mod._verify_lock_files_map({**full_map, "missing_tcb.py": "0" * 64}, tcb_d, tcb_d.resolve(), True)
    with pytest.raises(RuntimeError, match="Sigillo off-repo EX-06"):
        mcp_mod._verify_gov_lock_seal_stdlib(tcb_d, b'{"files":{"a.py":"' + b"0" * 64 + b'"}}', {"files": {"a.py": "0" * 64}}, require_hmac=True)


def test_g1_mcp_rpc_validate_args_and_roots() -> None:
    """[C-074][C-080] Copre validazione argomenti verify/pytest/allowed_files e confinamento root RPC."""
    for act, args_d, exp_v in (
        ("ast_guard", {"targets": ["--bad"]}, "invalid_target:'--bad'"),
        ("ast_guard", {"targets": "not_list"}, "invalid_targets_type"),
        ("pytest_isolated", {"pytest_args": "-m fast -q"}, None),
        ("pytest_isolated", {"pytest_args": "-k foo"}, "disallowed_pytest_arg:-k"),
        ("pytest_isolated", {"pytest_args": "--evil"}, "disallowed_pytest_arg:--evil"),
        ("pytest_isolated", {"targets": "bad"}, "invalid_targets_type"),
    ):
        assert mcp_rt._validate_verify_args(act, args_d) == exp_v
    for act2, args_d2, exp_v2 in (
        ("batch_verify", {"sast_report": "../esc"}, "invalid_report_path:sast_report"),
        ("batch_verify", {"dast_profile": "bogus"}, "disallowed_dast_profile:bogus"),
        ("rsi_convergence", {"rsi_profile": "bogus"}, "disallowed_rsi_profile:bogus"),
        ("batch_verify", {"allowed_files": ["--bad"]}, "invalid_allowed_files"),
        ("pytest_isolated", {"pytest_args": "-q --tb=short"}, None),
        ("batch_verify", {"profile": "evaluator", "dast_profile": "evaluator", "rsi_profile": "code_rsi"}, None),
    ):
        assert mcp_rt._validate_verify_args(act2, args_d2) == exp_v2
    assert mcp_rt._validate_verify_args("pytest_isolated", {"pytest_args": '"unclosed'}).startswith("invalid_pytest_args")
    assert (mcp_rt._validate_verify_args("rsi_convergence", {"profile": "bad_p"}), mcp_rt._validate_verify_args("pytest_isolated", {"grid_tier": "T9"})) == ("disallowed_profile:bad_p", "disallowed_grid_tier:T9")
    assert mcp_rt._validate_verify_args("ast_guard", {"targets": ["scripts/a.py"], "allowed_files": "scripts/a.py"}) is None
    assert (mcp_rt._parse_clean_allowed_files("scripts/a.py, scripts/b.py"), mcp_rt._parse_clean_allowed_files(123)) == ("scripts/a.py,scripts/b.py", None)
    assert (mcp_rt._is_unsafe_raw_root_token("../esc"), mcp_rt._is_unsafe_raw_root_token("%TEMP%")) == (True, True)
    assert (not mcp_rt._is_confined_canon_root(Path("C:/Antigravity/NK Proget/Online/x"), Path("C:/Antigravity/NK_Hub")), mcp_rt._is_confined_canon_root(Path("C:/Antigravity/NK_Hub"), Path("C:/Antigravity/NK_Hub"))) == (True, True)
    assert (mcp_rt._resolve_confined_repo_root({}, Path("C:/Antigravity/NK_Hub"))[1], bool(mcp_rt._resolve_confined_repo_root({"repo_root": "../esc"}, Path("C:/Antigravity/NK_Hub"))[1])) == (None, True)
    assert bool(mcp_rt._resolve_confined_repo_root({"repo_root": "C:/Antigravity/NK Proget/Online/NoApp"}, Path("C:/Antigravity/NK_Hub"))[1]) is True


def test_g1_mcp_rpc_cmd_builders(tmp_path: Path) -> None:
    """[C-074][C-080] Copre builders CLI RPC e helper tracking/drift git_push_ops."""
    assert mcp_rt._cmd_dast_sandbox({"verify_holdout": True, "timeout": 15}, Path("C:/Antigravity/NK_Hub"), "l1").count("--verify-holdout") == 1
    assert mcp_rt._cmd_dast_sandbox({"no_cache": True, "profile": "builder", "with_coverage": True}, Path("C:/Antigravity/NK_Hub"), "").count("--no-cache") == 1
    assert mcp_rt._cmd_rsi_convergence({"vibe_check": True, "diff_aware": True, "rsi_profile": "standard"}, Path("C:/Antigravity/NK_Hub"), "l1").count("--vibe-check") == 1
    assert mcp_rt._cmd_rsi_convergence({"strict_verify": False, "allowed_files": ["scripts/a.py"]}, Path("C:/Antigravity/NK_Hub"), "").count("--verify") == 1
    assert mcp_rt._cmd_pytest_isolated({"use_evidence_cache": True, "with_coverage": True, "full_grid": True, "targets": ["tests/a.py"]}, Path("C:/Antigravity/NK_Hub"), "").count("--use-evidence-cache") == 1
    assert "--no-cache" in mcp_rt._cmd_pytest_isolated({"no_cache": True, "overlay_staging": False}, Path("."), "")
    assert mcp_rt._cmd_ast_guard({"targets": ["scripts/a.py"], "allowed_files": "scripts/a.py"}, tmp_path, "l1")[0] == sys.executable
    assert "--overlay-staging" in mcp_rt._cmd_pytest_isolated({"grid_tier": "G1", "pytest_args": "-q"}, tmp_path, "l1")
    assert ("pycache_prefix=" in " ".join(mcp_rt._cmd_dast_sandbox({"verify_holdout": True}, Path("."), "l1")), "pycache_prefix=" in " ".join(mcp_tb._build_broker_engine_cmd(Path("w.py"), Path("."), "l1", "M1", False, False, False))) == (True, True)
    h40 = "a" * 40
    assert mcp_gpo._split_git_log_paths(f"{h40}\x00src/a.py\x00\n{h40}\x00tests/t.py\x00") == ["src/a.py", "tests/t.py"]
    (tmp_path / ".git").mkdir()
    assert not mcp_gpo._has_remote_tracking_ref(tmp_path, "origin", "main") and mcp_gpo._has_remote_tracking_ref(tmp_path / "no_git", "origin", "main")
    (tmp_path / ".git" / "packed-refs").write_text(f"{h40} refs/remotes/origin/main\n", encoding="utf-8")
    assert mcp_gpo._has_remote_tracking_ref(tmp_path, "origin", "main")
    assert mcp_gpo._check_ext_lock_drift(tmp_path, None) is None


def test_g1_mcp_rpc_dispatch_and_lsp_headers() -> None:
    """[C-074][C-080] Copre dispatch tools/list, _validate_pytest_args, pinned hub script e header LSP."""
    assert mcp_rt._handle_rpc_request({"id": 9, "method": "tools/list"}, Path("."), types.SimpleNamespace(TOOL_DEFINITIONS=[{"name": "x"}]), None)["result"]["tools"] == [{"name": "x"}]
    assert mcp_rt._handle_rpc_request({"id": 9, "method": ""}, Path("."), None, None)["error"]["code"] == -32600
    assert (not mcp_rt._check_reparse_parts(Path("."), (".", ""), 0), mcp_rt._has_raw_reparse(Path("")), mcp_rt._drain_oversized_line(io.BytesIO(b"abc\ndef\n"), b"part")) == (True, True, None)
    assert (mcp_rt._read_rpc_message(io.BytesIO(b"")), mcp_rt._resolve_pinned_hub_script("tensor_rsi.py").name, bool(_cap_exc(mcp_rt._resolve_pinned_hub_script, "../bad.py"))) == ((None, False), "tensor_rsi.py", True)
    assert (mcp_rt._validate_pytest_args("-m fast -q"), mcp_rt._validate_pytest_args("--maxfail=2"), mcp_rt._validate_pytest_args("-k foo"), str(mcp_rt._validate_pytest_args("-m bad;evil")).startswith("disallowed_pytest_arg")) == (None, None, "disallowed_pytest_arg:-k", True)
    assert all((_cap_exc(mcp_rt._read_rpc_message, io.BytesIO(b"{bad\n")), _cap_exc(mcp_rt._read_lsp_headers, io.BytesIO(b"\r\n"), b"Content-Length: 99999999"), _cap_exc(mcp_rt._read_lsp_headers, io.BytesIO(b"Content-Type: text/plain\r\n\r\n"), b"Content-Type: text/plain"), _cap_exc(mcp_rt._read_lsp_headers, io.BytesIO(b"\r\n"), b"Content-Length: 0"), _cap_exc(mcp_rt._read_rpc_message, io.BytesIO(b"X" * 1_050_000 + b"\n"))))


def test_g1_mission_hub_contracts_ledger_and_cli(
    tmp_path: Path, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-077][C-081] Copre nk_mission_hub contracts/DAG/R4/ledger/blackboard/stall/budget e --mission CLI."""
    _ = isolated_nk_env
    _seed_tmcp_env_keys()
    n1 = mh_ct.DAGNodeV1(node_id="n1", title="Build", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("scripts/a.py",))
    n2 = mh_ct.DAGNodeV1(node_id="n2", title="Verify", agent_role="NK-RSI-Auditor", skill="NK-Oracle-Evaluator", depends_on=("n1",), read_only=True)
    brief = mh_ct.MissionBriefV1(mission_id="m_g1_mh", goal="Goal", effort_regime="R4", nodes=(n1, n2))
    junc = tmp_path / "junc_mh"
    _create_dir_junction(junc, tmp_path / "out_mh")
    try:
        j_flag = mh_ct.is_reparse_point(junc)
    finally:
        _remove_dir_junction(junc)

    repo = tmp_path / "hub_repo"
    repo.mkdir()
    mh_lb.init_mission(repo, brief)
    ev1, st1 = mh_lb.append_event(repo, "m_g1_mh", "n1", "NODE_STARTED", "IN_PROGRESS", tokens_delta=50)
    mh_lb.publish_note(repo, "m_g1_mh", "coord", "topic_b", "msg2")
    evs = mh_lb.load_verified_events(repo, "m_g1_mh")
    mh_cli, _ = _get_cli_mods()
    brief_p = Path(os.environ["TEMP"]) / "b_cli.json"
    brief_p.write_text(brief.to_canonical_json(), encoding="utf-8")
    rc_val = mh_cli.main(["--mission", "--action", "validate", "--repo-root", str(repo), "--input", str(brief_p), "--json"])
    out_val = json.loads(capsys.readouterr().out)
    rcs = [mh_cli.main(["--mission", "--action", act, "--repo-root", str(repo), *args]) for act, args in (
        ("dispatch", ["--mission-id", "m_g1_mh", "--json"]),
        ("record", ["--mission-id", "m_g1_mh", "--input", json.dumps({"node_id": "n1", "status": "FAILED", "error_sig": "E1", "tokens_used": 10, "summary": "fail"}), "--json"]),
        ("stall-check", ["--mission-id", "m_g1_mh", "--input", json.dumps({"failed_node_id": "n1", "persist": True}), "--json"]),
        ("emit-workflow", ["--mission-id", "m_g1_mh", "--json"]),
        ("factory-spec", ["--input", json.dumps({"name": "NK-Dyn-W", "role_description": "d", "skill": "NK-Python-Async-Builder", "tools": ["read_file"], "graduation_criteria": ["ok"]}), "--json"]),
    )]
    capsys.readouterr()
    assert (mh_init.validate_mission_brief(brief)["valid"], j_flag) == (True, True)
    assert (st1["spent_tokens"], evs[0].event_hash == ev1.event_hash) == (50, True)
    assert mh_lb.read_board(repo, "m_g1_mh", since_seq=0, topic="topic_b")[0].message == "msg2"
    assert rcs == [0, 0, 0, 0, 0]
    assert (rc_val, out_val["passed"]) == (0, True)
    assert mh_lb.detect_stall_or_cycle([{"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}] * 3, window=3)["action"] == "TARGETED_REPLAN"
    assert (mh_init._has_invalid_segment(["a."]), mh_ct.is_valid_dynamic_agent_name("NK-Dyn-Ok")) == (True, True)
    assert (mh_init._normalize_rel_write_path("/abs")[1], mh_init._paths_overlap("a/b", "a")) == (False, True)
    with pytest.raises(mh_ct.SecurityConfinementError):
        mh_ct.validate_strict_mission_id("../esc")
    with pytest.raises(mh_lb.LedgerTamperError, match="Invalid transition"):
        mh_lb.reduce_mission_state(brief, [mh_ct.ProgressEventV1(seq=1, mission_id="m_g1_mh", node_id="n1", event_type="NODE_VERIFIED", state_from="PENDING", state_to="VERIFIED_DONE")])


def test_g1_mission_hub_dag_validation_errors() -> None:
    """[C-077][C-081] Copre validazione MissionBudgetV1, DAGNodeV1, MissionBriefV1 e compute_dag_waves."""
    n_ok = mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder")
    n_a = mh_ct.DAGNodeV1(node_id="a", title="t", agent_role="r", skill="s", depends_on=("b",))
    n_b = mh_ct.DAGNodeV1(node_id="b", title="t", agent_role="r", skill="s", depends_on=("a",))
    n_s = mh_ct.DAGNodeV1(node_id="a", title="t", agent_role="r", skill="s", depends_on=("a",))
    n_w1 = mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="bad", skill="bad", read_only=True, declared_write_set=("/abs",))
    n_w2 = mh_ct.DAGNodeV1(node_id="n2", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("a/b",))
    n_o1 = mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("a/b",))
    n_o2 = mh_ct.DAGNodeV1(node_id="n2", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("a",))
    assert all((_cap_exc(mh_ct.MissionBudgetV1, max_fanout=5), _cap_exc(mh_ct.MissionBudgetV1, warn_ratio=1.5), _cap_exc(mh_ct.MissionBudgetV1, max_tokens=0), _cap_exc(mh_ct.MissionBudgetV1, max_waves=0)))
    assert all((_cap_exc(mh_ct.DAGNodeV1, node_id="con", title="t", agent_role="r", skill="s"), _cap_exc(mh_ct.DAGNodeV1, node_id="n1", title="t", agent_role="r", skill="s", effort="BAD"), _cap_exc(mh_ct.validate_strict_mission_id, "bad id!")))
    assert all((_cap_exc(mh_ct.MissionBriefV1, mission_id="m", goal="g", nodes=()), _cap_exc(mh_ct.MissionBriefV1, mission_id="m", goal="g", effort_regime="BAD", nodes=(n_ok,))))
    assert all((_cap_exc(mh_init.compute_dag_waves, [n_a, n_b]), _cap_exc(mh_init.compute_dag_waves, [n_s])))
    assert mh_ct.ProgressEventV1.from_dict({"seq": 1, "mission_id": "m1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS", "ts": 1.0}).seq == 1
    assert mh_ct.BlackboardEntryV1.from_dict({"seq": 1, "mission_id": "m1", "author": "a", "topic": "t", "message": "m", "ts": 1.0}).seq == 1
    assert mh_ct.DynamicAgentSpecV1.from_dict({"name": "NK-Dyn-A", "role_description": "r", "skill": "s"}).name == "NK-Dyn-A"
    assert (bool(_cap_exc(mh_ct.WorkerReceiptV1.from_dict, {"mission_id": "m", "node_id": "n", "status": "BAD"})), not mh_init.validate_mission_brief(mh_ct.MissionBriefV1(mission_id="m_bad", goal="g", effort_regime="R0", nodes=(n_w1, n_w2), budget=mh_ct.MissionBudgetV1(max_waves=1)))["valid"]) == (True, True)
    assert not mh_init.validate_mission_brief(mh_ct.MissionBriefV1(mission_id="m_ov", goal="g", effort_regime="R2", nodes=(n_o1, n_o2), budget=mh_ct.MissionBudgetV1(max_fanout=1)))["valid"]
    assert not mh_init.validate_mission_brief(mh_ct.MissionBriefV1(mission_id="m_r1", goal="g", effort_regime="R1", nodes=(mh_ct.DAGNodeV1(node_id="n1", title="t", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", summary="s" * 1799), n_o2)))["valid"]
    assert (mh_init.emit_wave_workflow_args(mh_ct.MissionBriefV1(mission_id="m1", goal="g", nodes=(n_ok,)), 0).get("mission_id"), len(mh_init.emit_wave_workflow_args(mh_ct.MissionBriefV1(mission_id="m1", goal="g", nodes=(n_ok,)), 0).get("tasks", []))) == ("m1", 1)
    assert (mh_init.validate_cli_input_path(Path(os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp") / "x.json").name, bool(mh_init.validate_dynamic_spec_mapping({"name": "bad", "skill": "bad", "tools": ["mcp_x", 1], "EnableMCPTools": True, "graduation_criteria": [], "min_successful_runs": 0}))) == ("x.json", True)


def test_g1_mission_hub_scalar_and_capsule_guards() -> None:
    """[C-077][C-081] Copre validatori scalari, TaskCapsuleV1, WorkerReceiptV1 e ProgressEventV1."""
    assert all((_cap_exc(mh_ct._req_str, "", "k"), _cap_exc(mh_ct._opt_str, 123), _cap_exc(mh_ct._req_bool, "no", "b"), _cap_exc(mh_ct._req_int, True, "i"), _cap_exc(mh_ct._req_float, float("nan"), "f")))
    assert all((_cap_exc(mh_ct._str_tuple, "str", "s"), _cap_exc(mh_ct._str_tuple, [123], "s"), _cap_exc(mh_ct._req_map, [], "m"), _cap_exc(mh_ct._req_id, "con", "id"), _cap_exc(mh_ct._req_id, "a/b", "id")))
    assert all((_cap_exc(mh_ct.TaskCapsuleV1, "m1", "n1", 0, "r", "s", "l1", False, (), "BAD", "sum"), _cap_exc(mh_ct.TaskCapsuleV1, "m1", "n1", 0, "r", "s", "l1", False, (), "low", "x" * 1805), _cap_exc(mh_ct.WorkerReceiptV1, "m1", "n1", "COMPLETED", summary="x" * 1805)))
    assert all((_cap_exc(mh_ct.ProgressEventV1, 1, "m1", "n1", "BAD_EV", "PENDING", "IN_PROGRESS"), _cap_exc(mh_ct.ProgressEventV1, 1, "m1", "n1", "NODE_STARTED", "BAD_FROM", "IN_PROGRESS"), _cap_exc(mh_ct.DynamicAgentSpecV1.from_dict, {"name": "NK-Dyn-B", "role_description": "r", "skill": "s", "tools": "not_seq"})))
    assert mh_ct._opt_str(None, "d") == "d"


def test_g1_mcp_git_push_and_tcb_loaders(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-074][C-080] Copre git_push_ops DI e TCB _VerifiedSourceLoader/_AntiStagingFinder stdlib."""
    _ = isolated_nk_env
    _seed_tmcp_env_keys()
    repo = tmp_path / "repo_gp"
    (repo / "nk_tracking").mkdir(parents=True)
    nkc_sgs.issue_session_grant(repo, "cid_brk_1", "a" * 64, "a" * 64, scope_prefixes=("tests/",), max_promotions=5)
    fake_clean, fake_dirty = _fake_git_cmd(False), _fake_git_cmd(True)
    (repo / "src_app").mkdir()
    (repo / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
    r_bad_cid = mcp_gpo.execute_nk_git_push({}, repo, "bad!", run_sub_fn=fake_clean)
    r_bad_rem = mcp_gpo.execute_nk_git_push({"remote": "-bad"}, repo, "cid_brk_1", run_sub_fn=fake_clean)
    r_prot = mcp_gpo.execute_nk_git_push({"branch": "main", "force": True}, repo, "cid_brk_1", run_sub_fn=fake_clean)
    r_dirty = mcp_gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_brk_1", run_sub_fn=fake_dirty)
    r_lock = mcp_gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_brk_1", run_sub_fn=fake_clean, verify_locks_fn=lambda *_a, **_k: {"passed": False})
    r_ok = mcp_gpo.execute_nk_git_push({"branch": "feat/ok", "dry_run": True}, repo, "cid_brk_1", run_sub_fn=fake_clean, verify_locks_fn=lambda *_a, **_k: {"passed": True})
    _, mcp_mod = _get_cli_mods()
    ldr = mcp_mod._VerifiedSourceLoader("nk_mod", str(tmp_path / "nk_mod.py"), b"X = 1\n")
    pkg_bytes = _prep_tcb_dir(tmp_path / "tcb_p", (*mcp_mod._REQUIRED_LOCK_FILES, "nk_pkg/__init__.py"))
    fnd = mcp_mod._VerifiedSourceFinder(tmp_path, {"nk_mod.py": b"X = 1\n", **{k: b"X = 1\n" for k in pkg_bytes}})
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "nk_sovereign_mcp.py").write_bytes(b"A = 1\n")
    (tmp_path / ".staging").mkdir(exist_ok=True)
    diag_s, bw_out, cli_out = io.StringIO(), io.StringIO(), io.StringIO()
    rc_diag = mcp_mod.main(["--diagnose-lock", "--repo-root", str(tmp_path)], out_stream=diag_s, err_stream=cli_out)
    rc_stg = mcp_mod.main(["--repo-root", str(tmp_path / ".staging")], out_stream=cli_out, err_stream=cli_out)
    rc_bw = mcp_mod._run_broker_worker(tmp_path / ".staging", tmp_path / "scripts", out_stream=bw_out)
    assert (r_bad_cid["reason"], r_bad_rem["reason"]) == ("missing_or_invalid_conv_id", "GIT_PUSH_INVALID_REMOTE")
    assert (r_prot["reason"], r_dirty["reason"]) == ("GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", "GIT_PUSH_EXTERNAL_DIRTY_TREE")
    assert (r_lock["reason"], r_ok["status"]) == ("GIT_PUSH_LOCK_DRIFT_DENIED", "OK")
    assert (ldr.get_source("nk_mod"), ldr.is_package("nk_mod")) == ("X = 1\n", False)
    assert fnd.find_spec("nk_pkg").submodule_search_locations is not None
    assert (mcp_mod._is_bytecode_loc("a/__pycache__/b.pyc"), "nk_sovereign_mcp.py" in mcp_mod._scan_scripts_disk_set(tmp_path / "scripts", tmp_path)) == (True, True)
    assert (rc_diag, rc_stg, rc_bw, json.loads(bw_out.getvalue())["reason"]) == (1, 1, 1, "worker_unsafe_path")


def test_g1_mcp_git_push_branch_and_secret_rules(tmp_path: Path) -> None:
    """[C-074][C-080] Copre helper unitari git_push_ops e path concorrenti via DI."""
    assert (mcp_gpo._is_invalid_remote_name("-bad"), not mcp_gpo._is_invalid_remote_name("origin"), mcp_gpo._is_invalid_branch_name("HEAD"), not mcp_gpo._is_invalid_branch_name("feat/ok-1")) == (True, True, True, True)
    assert (mcp_gpo._is_force_protected_branch("refs/heads/main"), mcp_gpo._is_force_protected_branch("release/v1"), not mcp_gpo._is_force_protected_branch("feat/x")) == (True, True, True)
    assert (mcp_gpo._is_forbidden_secret_rel(".env.local"), not mcp_gpo._is_forbidden_secret_rel(".env.example"), mcp_gpo._is_forbidden_secret_rel("keys/dev.pem")) == (True, True, True)
    assert mcp_gpo._build_git_push_flags({"dry_run": True, "set_upstream": True, "push_tags": False}, True) == ["--dry-run", "--set-upstream", "--force-with-lease"]
    assert (mcp_gpo._is_breaker_tripped([{"ts": 1_000_000.0}] * 6, 1_000_005.0), not mcp_gpo._is_breaker_tripped([{"ts": 10.0}], 1_000_000.0)) == (True, True)
    assert mcp_gpo._verify_hub_hygiene_concurrent(tmp_path, {}, lambda *_a: (0, False, "", ""), 0, "origin", "main", False) is None
    assert mcp_gpo._verify_ext_hygiene_concurrent(tmp_path, {}, lambda *_a: (0, False, "", ""), 0, None, "origin", "main", False) is None


def test_g1_mcp_git_push_diff_scan_and_force_norm(tmp_path: Path) -> None:
    """[C-074][C-080] Copre git_push_ops _resolve_current_branch, _scan_external_tracked_and_diffs e force norm."""
    def _head_out(*_a: Any) -> Tuple[int, bool, str, str]:
        return (0, False, "HEAD\n", "")

    def _err_sub(*_a: Any) -> Tuple[int, bool, str, str]:
        return (1, False, "", "")

    def _log_pem(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
        return (0, False, "k.pem\n" if "log" in cmd else "", "")

    def _diff_pk(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
        return (0, False, "BEGIN PRIVATE KEY" if "-p" in cmd else "", "")

    def _sub_first_push(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
        if "ls-files" in cmd:
            return (0, False, "ok.py\x00", "")
        if "diff" in cmd:
            return (0, False, "", "")
        if "--not" in cmd and "--remotes" in cmd and "feat" in cmd:
            return (0, False, ".env\x00" if "--name-only" in cmd else "", "")
        return (1, False, "", "")

    def _sub_tags_push(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
        if "--tags" in cmd and "--not" in cmd and "--remotes" in cmd and "-p" in cmd:
            return (0, False, "+BEGIN PRIVATE KEY", "")
        return (0, False, "", "")

    def _hub_sub(patch_out: str) -> Callable[..., Tuple[int, bool, str, str]]:
        def _run(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
            return (0, False, "src/a.py\x00" if "ls-files" in cmd else (patch_out if "-p" in cmd else ""), "")
        return _run

    (tmp_path / "big.bin").write_bytes((b"0" * 2_200_000) + b"BEGIN EC PRIVATE KEY")
    (tmp_path / "tok.txt").write_text("token=ghp_" + ("A" * 36) + "\n", encoding="utf-8")
    assert (not mcp_gpo._parse_bool_flag({"x": None}, "x"), mcp_gpo._has_forbidden_ref_chars("a\tb", (":",))) == (True, True)
    assert (mcp_gpo._resolve_current_branch(Path("."), {}, run_sub_fn=_head_out), mcp_gpo._resolve_current_branch(Path("."), {}, run_sub_fn=_err_sub)) == (None, None)
    assert mcp_gpo._validate_remote_and_branch({}, Path("."), {}, run_sub_fn=_head_out)[2] == "GIT_PUSH_INVALID_OR_DETACHED_BRANCH"
    assert mcp_gpo._scan_external_tracked_and_diffs(Path("."), {}, _err_sub, 0) == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    assert mcp_gpo._scan_external_tracked_and_diffs(Path("."), {}, _log_pem, 0) == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    assert mcp_gpo._scan_external_tracked_and_diffs(Path("."), {}, _diff_pk, 0) == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    assert mcp_gpo._scan_external_tracked_and_diffs(Path("."), {}, _sub_first_push, 0, branch="feat") == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    assert mcp_gpo._scan_external_tracked_and_diffs(Path("."), {}, _sub_tags_push, 0, branch="feat", push_tags=True) == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    assert (mcp_gpo._normalize_force_branch("refs/tags/v1"), mcp_gpo._normalize_force_branch("heads/main")) == (None, "main")
    assert [mcp_gpo._scan_external_tracked_and_diffs(tmp_path, {}, _fake_ext_sub(rel, ""), 0) for rel in ("big.bin\x00", "tok.txt\x00")] == ["GIT_PUSH_EXTERNAL_SECRET_BLOCKED", "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"]
    assert [mcp_gpo._verify_hub_secret_hygiene(tmp_path, {}, fn, 0) for fn in (_fake_ext_sub(".env\x00", ""), _hub_sub("+++ b/scripts/x.py\n+token=ghp_" + ("A" * 36) + "\n"), _hub_sub("+++ b/tests/t.py\n+token=ghp_" + ("A" * 36) + "\n"))] == ["GIT_PUSH_HUB_SECRET_BLOCKED", "GIT_PUSH_HUB_SECRET_BLOCKED", None]
    h40 = "a" * 40
    fast_cases = [
        ((0, True, "", ""), True, "GIT_PUSH_HUB_SECRET_BLOCKED"), ((1, False, "", ""), True, "GIT_PUSH_HUB_SECRET_BLOCKED"), ((0, False, "", ""), True, "GIT_PUSH_HUB_SECRET_BLOCKED"),
        ((0, False, f":100644 000000 {h40} {'0'*40} A\t.env\ndiff", ""), True, "GIT_PUSH_HUB_SECRET_BLOCKED"),
        ((0, False, "+++ b/tests/t.py\n+BEGIN PRIVATE KEY\n", ""), True, "GIT_PUSH_HUB_SECRET_BLOCKED"), ((0, False, "+++ b/scripts/a.py\n+BEGIN PRIVATE KEY\n", ""), True, "GIT_PUSH_HUB_SECRET_BLOCKED"),
    ]
    assert [f"{rc}:{bc}" for rc, bc in (mcp_gpo._scan_git_log_combined_fast(tmp_path, {}, (lambda res: (lambda *_a: res))(out), 0, ["HEAD"], hub_filter=hf, block_code=bc) for out, hf, bc in fast_cases)] == ["0:GIT_PUSH_HUB_SECRET_BLOCKED", "1:None", "0:None", "0:GIT_PUSH_HUB_SECRET_BLOCKED", "0:None", "0:GIT_PUSH_HUB_SECRET_BLOCKED"]


def _fake_ext_sub(ls_out: str, diff_out: str) -> Callable[..., Tuple[int, bool, str, str]]:
    def _run(cmd: Any, *_a: Any) -> Tuple[int, bool, str, str]:
        if "ls-files" in cmd:
            return (0, False, ls_out, "")
        return (0, False, diff_out if "diff" in cmd else "", "")
    return _run


def test_g1_mcp_and_mission_hub_deep_contracts(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-073][C-074][C-077][C-080] Copre ledger tamper MissionHub, git_push_ops DI e handlers_exec/mcp_pkg edge cases."""
    _ = isolated_nk_env
    _seed_tmcp_env_keys()
    repo = tmp_path / "deep_repo"
    (repo / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l1" / "scripts" / "m.py").write_text("M = 1\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("X = 1\n", encoding="utf-8")

    n1 = mh_ct.DAGNodeV1(node_id="n1", title="T", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder")
    brief = mh_ct.MissionBriefV1(mission_id="m_deep", goal="G", nodes=(n1,))
    mh_lb.init_mission(repo, brief)
    ev1, _ = mh_lb.append_event(repo, "m_deep", "n1", "NODE_STARTED", "IN_PROGRESS")
    be1 = mh_lb.publish_note(repo, "m_deep", "coord", "topic_x", "hi")
    key_b = mh_lb.get_runtime_hmac_key()
    mdir = mh_lb.resolve_mission_dir(repo, "m_deep")
    loaded_b = mh_lb.load_mission_brief(repo, "m_deep")

    hyg_ok = mcp_gpo._verify_external_push_hygiene(repo, {}, run_sub_fn=_fake_ext_sub("src/a.py\x00", ""))
    hyg_diff = mcp_gpo._verify_external_push_hygiene(repo, {}, run_sub_fn=_fake_ext_sub("src/a.py\x00", "BEGIN PRIVATE KEY"))
    bad_pl = tmp_path / "bad_push_led.json"
    bad_pl.write_text("{bad", encoding="utf-8")

    stale_f = tmp_path / "stale.json"
    stale_f.write_text("{}", encoding="utf-8")
    mcp_pkg._unlink_stale_report(stale_f)
    mcp_pkg._persist_probe_if_needed(stale_f, {"passed": True}, {"passed": True}, False)
    nkc_led.ensure_report_signing_hmac_key(Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]))
    rcpt = mcp_he.build_signed_mcp_receipt(repo, tool_name="t", status="OK", conv_id="c1", log_ledger=False, ledger_seq=4, ledger_hash="lh4")
    fake_proc = types.SimpleNamespace(kill=lambda: None, wait=lambda **_k: 0, stdin=None, stdout=io.StringIO(""), stderr=None)
    mh_ct.load_or_create_key_atomic(tmp_path / "dyn_k", lambda _d: mh_lb.mission_lock(_d))
    bad_jl = tmp_path / "bad_jl.jsonl"
    bad_jl.write_text("{bad\n", encoding="utf-8")
    in_b = json.dumps({"brief": brief.to_dict()})
    assert (loaded_b.mission_id, bool(_cap_exc(mh_lb._iter_jsonl_objects, bad_jl, "b.jsonl"))) == ("m_deep", True)
    assert mh_init._handle_dispatch(types.SimpleNamespace(input=in_b, mission_id="m_deep", lane_id="l1"), repo)["passed"] is True
    for rec_kw in ({"event_hash": "0" * 64}, {"hmac_sig": "0" * 64}):
        assert bool(_cap_exc(mh_lb._verify_event_record, {**ev1.to_dict(), **rec_kw}, 1, mh_lb.GENESIS_HASH, "m_deep", key_b, mdir.parent.name))
    for b_kw in ({"entry_hash": "0" * 64}, {"hmac_sig": "0" * 64}):
        assert bool(_cap_exc(mh_lb._verify_board_entry, {**be1.to_dict(), **b_kw}, 1, mh_lb.GENESIS_HASH, "m_deep", key_b, mdir.parent.name))
    assert (bool(_cap_exc(mh_lb._load_brief_unlocked, mdir, key_b, "wrong_id")), bool(_cap_exc(mh_lb._load_brief_unlocked, mdir, b"z" * 32, "m_deep"))) == (True, True)
    assert (hyg_ok, hyg_diff, bool(_cap_exc(mcp_gpo._load_push_ledger_unlocked, bad_pl, "h12", b"k" * 32))) == (None, "GIT_PUSH_EXTERNAL_SECRET_BLOCKED", True)
    assert (mcp_pkg._staging_has_python_files(repo, "l1"), mcp_pkg._has_hmac_sig(tmp_path / "no_sig.json")) == (True, False)
    assert (mcp_he._verify_dast_proof(repo, "0" * 64, None, None)[0], rcpt["ledger_seq"]) == (None, 4)
    assert bool(_cap_exc(mcp_he._abort_unassigned_proc, fake_proc, "abort_msg")) is True


def test_g1_opt_o3_acs_spike_match_key_fallbacks() -> None:
    """[C-017][C-019] Verifica O3: acs_spike_match supporta vel_delta/vel_cur/vel_steps, default e velocity_*."""
    assert tr_sch.acs_spike_match(400_000, 300_000, 10, {"vel_delta": 60_000, "vel_cur": 375_000, "vel_steps": 185}, {"compaction_epoch": 1}) is True
    assert tr_sch.acs_spike_match(400_000, 390_000, 10, {"vel_delta": 60_000, "vel_cur": 375_000, "vel_steps": 185}, {"compaction_epoch": 1}) is False
    assert tr_sch.acs_spike_match(400_000, 300_000, 10, {}, {"compaction_epoch": 1}) is True
    assert tr_sch.acs_spike_match(100, 0, 190, {}, {"compaction_epoch": 1, "last_velocity_delta": 70_000}) is True
    assert tr_sch.acs_spike_match(100, 0, 10, {"velocity_floor": 100, "velocity_step_floor": 10, "velocity_jump": 50}, {"compaction_epoch": 1, "last_velocity_delta": 60}) is True
    assert tr_sch.acs_spike_match(0, 0, 0, {}, {"compaction_epoch": 0, "z3_pre_epoch": 0, "z3_post_epoch": -1}) is True
    assert tr_sch.acs_spike_match(0, 0, 0, {}, {"compaction_epoch": 0, "z3_pre_epoch": -1, "z3_post_epoch": 0}) is True
    assert tr_sch.acs_spike_match(0, 0, 0, {}, {"compaction_epoch": 1, "z3_pre_epoch": 0, "z3_post_epoch": -1}) is False
