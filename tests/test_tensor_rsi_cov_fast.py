# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for tensor_rsi helpers, v4/pareto gates, auth, and config."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.tensor_rsi.pareto_gates import (
    _has_active_staged_py,
    evaluate_pareto_decision,
    evaluate_tier0_hard_gates,
)
from _internal.tensor_rsi.schema_helpers import (
    NoveltyGate,
    _read_fastguard_for_policy,
    acs_spike_match,
    check_conservation_invariants,
    check_state_cas,
    evaluate_tier1_pairs,
    next_ledger_prev_hash,
    parse_verified_active_file,
    resolve_fg_numbers,
    scan_cand_tree,
    select_cell_ops,
    select_prior_signature,
    validate_segment_id,
    validate_session_record,
    write_new_key_exclusive,
)
from _internal.tensor_rsi.schemas import (
    MetricSnapshot,
    PrimaryInvariantVector,
    SecondaryQualityVector,
    TensorRSIStateTicket,
)
from _internal.tensor_rsi.ticket_auth import (
    TicketAuthError,
    commit_session_ticket,
    derive_hmac_seed_int,
    load_verified_session_state,
    strict_json_loads,
    verify_ticket_signature,
)
from _internal.tensor_rsi.v3_config import (
    _apply_nonneg_int_fields,
    _extract_merged_acs_section,
    _read_saturation_thresholds_doc,
    _resolve_acs_fallback_steps,
    get_model_tier_maps,
    load_tensor_v3_config,
    resolve_profile_for_track,
)
from _internal.tensor_rsi.v4_gates import (
    _resolve_memory_script,
    _sanitize_cli_arg,
    compute_intake_halt_and_reason,
    compute_next_stall_count,
    evaluate_intake_gate_1,
    evaluate_intra_wave_gate_2,
    evaluate_rsi_gate_1_pre_wave,
    evaluate_rsi_gate_2_intra_wave,
    evaluate_rsi_gate_3_post_mission,
    extract_conv_id_from_input,
    load_rsi_v4_config,
    record_reflexion_lazy,
    should_record_reflexion_v4,
)

pytestmark = pytest.mark.fast


def _mk_snap(**overrides: Any) -> MetricSnapshot:
    base: Dict[str, Any] = {
        "intent_track": "CODE_TRACK",
        "g_hard": 1,
        "q_v2": 90.0,
        "tests_total": 10,
        "failed_tests": 0,
        "tests_skipped": 0,
        "dast_passed": 1,
        "gt14_governance_ok": 1,
        "twin_parity_ok": 1,
        "certification_tier": "CERTIFIED_PASS",
        "state_hash": "a" * 64,
        "primary": PrimaryInvariantVector(p_pass=1.0, k_mut=0.88, c_branch=0.86),
        "secondary": SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.85, v_eff=0.80, v_ste100=0.90),
    }
    base.update(overrides)
    return MetricSnapshot(**base)


def test_schema_helpers_keys_cas_session_and_active(tmp_path: Path) -> None:
    key_p = tmp_path / "keys" / "k.key"
    assert (
        write_new_key_exclusive(key_p, b"secret1", lambda *a, **k: (True, ""), RuntimeError)
        == b"secret1"
    )
    assert (
        write_new_key_exclusive(key_p, b"secret2", lambda *a, **k: (True, ""), RuntimeError)
        == b"secret1"
    )
    empty_k = tmp_path / "keys" / "empty.key"
    empty_k.write_bytes(b"   ")
    with pytest.raises(RuntimeError, match="vuota"):
        write_new_key_exclusive(empty_k, b"s", lambda *a, **k: (True, ""), RuntimeError)

    st_p = tmp_path / "state.json"
    with pytest.raises(RuntimeError, match="CAS_CONFLICT"):
        check_state_cas(st_p, 2, "s1", "sha_exp", json.loads, RuntimeError)
    st_p.write_text(
        json.dumps({"active_ticket_sha256": "other", "closed": False}), encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="CAS_CONFLICT"):
        check_state_cas(st_p, 2, "s1", "sha_exp", json.loads, RuntimeError)
    with pytest.raises(RuntimeError, match="ACTIVE_SESSION_CONFLICT"):
        check_state_cas(st_p, 1, "s1", None, json.loads, RuntimeError)

    tkt = SimpleNamespace(
        session_id="s1",
        issued_at=100,
        ttl_seconds=50,
        step_seq=1,
        baseline_state_sha256="b1",
        policy_cell_hash="p1",
    )
    st_p.write_text(
        json.dumps(
            {
                "closed": False,
                "active_step_seq": 1,
                "active_ticket_sha256": "raw_sha",
                "baseline_state_sha256": "b1",
                "policy_cell_hash": "p1",
            }
        ),
        encoding="utf-8",
    )
    assert (
        validate_session_record(st_p, tkt, "raw_sha", False, False, 120, json.loads, RuntimeError)[
            "closed"
        ]
        is False
    )
    with pytest.raises(RuntimeError, match="TTL"):
        validate_session_record(st_p, tkt, "raw_sha", True, True, 500, json.loads, RuntimeError)

    act_p = tmp_path / "ACTIVE.json"
    act_p.write_text(json.dumps({"expires_at": 1, "accepted": False}), encoding="utf-8")
    unlinked: list[Path] = []
    assert (
        parse_verified_active_file(
            act_p,
            key_p,
            False,
            lambda *a: None,
            lambda p, **k: unlinked.append(p),
            json.loads,
            RuntimeError,
        )
        is None
    )
    assert unlinked == [act_p]


def test_schema_helpers_ledger_tree_acs_ops_novelty_and_conservation(tmp_path: Path) -> None:
    import re

    assert next_ledger_prev_hash(tmp_path / "none.jsonl", lambda p: {}, RuntimeError) == "0" * 64
    cand = tmp_path / "cand"
    (cand / "__pycache__").mkdir(parents=True)
    (cand / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (cand / "__pycache__" / "mod.pyc").write_bytes(b"0")
    tree = scan_cand_tree(cand, (".pyc",), lambda _: False, lambda s: s)
    assert list(tree.keys()) == ["mod.py"]

    with pytest.raises(ValueError, match="non valido"):
        validate_segment_id("../bad", "c1", re.compile(r"^[a-z0-9_]+$"))

    assert (
        acs_spike_match(400_000, 300_000, 10, {}, {"compaction_epoch": 2, "z3_pre_epoch": 2})
        is True
    )
    assert acs_spike_match(400_000, 300_000, 10, {}, {"last_velocity_delta": 70_000}) is True
    assert resolve_fg_numbers(None, None, {"last_actual_tokens": 50, "steps": 3}) == (50, 0, 3)

    assert select_cell_ops("Z3", "CODE_BUILD", "CODE_TRACK", 1, ()) == ()
    assert select_cell_ops("Z0", "SPEC_DOC", "DOC_TRACK", 1, ()) == ("OP_DOC_ALIGN",)
    assert "ISOLATED_SUBAGENT_SLICE" in select_cell_ops("Z1", "CODE_BUILD", "CODE_TRACK", 1, ())


def test_schema_helpers_tier1_novelty_prior_and_conservation() -> None:
    regs, imp = evaluate_tier1_pairs((("a", 0.5), ("b", 0.5)), (("a", 0.6), ("b", float("nan"))))
    assert imp is True
    assert "b:non_finite" in regs

    ng = NoveltyGate()
    assert ng.is_novel({"a.py": "def f():\n    return 1\n"})[0] is True
    assert ng.is_novel({"a.py": "def f():\n    return 1\n"})[0] is False
    assert ng.is_novel({"bad.py": "def (:"})[0] is True
    assert _read_fastguard_for_policy("invalid/cid") == {}
    assert select_prior_signature(is_doc_track=True) == "doc_track"
    assert select_prior_signature(k_mut=0.5) == "coverage_or_mutation"
    ok_c, drop = check_conservation_invariants(
        {"tests_total": 40, "contracts_covered": 5}, {"tests_total": 36, "contracts_covered": 5}
    )
    assert ok_c is True
    assert drop == ()


def test_v4_gates_all_stages_and_reflexion(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "nk_genome" / "configs" / "tensor_rsi"
    cfg_dir.mkdir(parents=True)
    cfg_p = cfg_dir / "tensor_rsi_v3.json"
    cfg_p.write_text(
        json.dumps(
            {
                "rsi_v4_gates": {
                    "gate_1_pre_wave": {"enabled": True, "max_fanout": 2},
                    "reflexion": {"enabled": False, "target_domain": "01_Bug_Diagnostics"},
                }
            }
        ),
        encoding="utf-8",
    )
    assert load_rsi_v4_config(tmp_path)["gate_1_pre_wave"]["max_fanout"] == 2
    assert (
        evaluate_rsi_gate_1_pre_wave(acs_zone="Z3", workspace_root=tmp_path).action
        == "HALT_Z3_HANDOFF"
    )
    assert (
        evaluate_rsi_gate_1_pre_wave(write_sets_disjoint=False, workspace_root=tmp_path).action
        == "TARGETED_REPLAN"
    )
    assert (
        evaluate_rsi_gate_1_pre_wave(fanout=4, workspace_root=tmp_path).action == "TARGETED_REPLAN"
    )
    assert evaluate_rsi_gate_1_pre_wave(fanout=1, workspace_root=tmp_path).passed is True

    assert (
        evaluate_rsi_gate_2_intra_wave(adr_invariant_violations=1, workspace_root=tmp_path).action
        == "ADR_AMENDMENT_REQUIRED"
    )
    assert (
        evaluate_rsi_gate_2_intra_wave(stall_count=1, workspace_root=tmp_path).action
        == "ESCALATE_PRO"
    )
    assert (
        evaluate_rsi_gate_2_intra_wave(novelty_ok=False, workspace_root=tmp_path).action
        == "TARGETED_REPLAN"
    )
    assert evaluate_rsi_gate_2_intra_wave(workspace_root=tmp_path).action == "PROCEED"

    hist = [{"accepted": True, "dry_run": 0}] * 3
    assert (
        evaluate_rsi_gate_3_post_mission(hist, accepted=True, workspace_root=tmp_path).action
        == "GRADUATE_CLADE"
    )
    assert (
        evaluate_rsi_gate_3_post_mission(hist, accepted=False, workspace_root=tmp_path).action
        == "RECORD_REFLEXION"
    )
    assert (
        evaluate_rsi_gate_3_post_mission([], accepted=True, workspace_root=tmp_path).action
        == "PROCEED"
    )


def test_v4_gates_helpers_and_reflexion_guards(tmp_path: Path) -> None:
    assert _sanitize_cli_arg("-flag\x00val", 20) == "r_-flag val"
    with pytest.raises(OSError, match="assente"):
        _resolve_memory_script(tmp_path)

    cfg_dir = tmp_path / "nk_genome" / "configs" / "tensor_rsi"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "tensor_rsi_v3.json").write_text(
        json.dumps({"rsi_v4_gates": {"reflexion": {"enabled": False}}}), encoding="utf-8"
    )
    rec = record_reflexion_lazy(tmp_path, session_id="s1", verdict="REJECT", rationale="r")
    assert rec["disabled"] is True
    assert should_record_reflexion_v4(tmp_path, {}, True) is False
    assert should_record_reflexion_v4(tmp_path, {"record_reflexion": True}, False) is True

    cell = SimpleNamespace(
        acs_zone="Z0",
        max_subagent_fanout=2,
        halt_for_handoff=False,
        intent="CODE_BUILD",
        max_rsi_iterations=0,
    )
    g1 = evaluate_intake_gate_1(tmp_path, cell, {"fanout": 1, "max_fanout": 1})
    assert g1.passed is True
    assert compute_intake_halt_and_reason(cell, g1) == (True, "HALT_CONTEXT_BUDGET")
    g2, esc = evaluate_intra_wave_gate_2(tmp_path, {"stall_count": 1}, {"stall_count": 0}, 0)
    assert g2.action == "ESCALATE_PRO"
    assert esc == "pro"
    assert extract_conv_id_from_input({"conv_id": "abc"}) == "abc"
    assert compute_next_stall_count({"stall_count": 2}, False) == 3
    assert compute_next_stall_count({"stall_count": 2}, True) == 0


def test_pareto_gates_tier0_tier1_and_tier2_verdicts(tmp_path: Path) -> None:
    stg = tmp_path / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    assert _has_active_staged_py(tmp_path) is True
    assert _has_active_staged_py(None) is False

    base = _mk_snap()
    conflict = _mk_snap(epistemic_conflict=True)
    assert evaluate_pareto_decision(base, conflict).verdict == "HALT_EPISTEMIC_CONFLICT"

    static_block = _mk_snap(certification_tier="STATIC_PASS", has_python_diff=True)
    assert evaluate_tier0_hard_gates(static_block, workspace_root=tmp_path)[0] == 0

    doc_fail = _mk_snap(intent_track="DOC_TRACK", broken_links=1, failed_tests=1)
    assert "broken_links==0" in evaluate_tier0_hard_gates(doc_fail)[1]

    t1_reg = _mk_snap(primary=PrimaryInvariantVector(p_pass=1.0, k_mut=0.82, c_branch=0.86))
    assert evaluate_pareto_decision(base, t1_reg).verdict == "REJECT_TIER1_REGRESSION"

    t2_band = _mk_snap(
        secondary=SecondaryQualityVector(v_sec_hyg=0.70, v_qual=0.95, v_eff=0.95, v_ste100=0.95)
    )
    assert evaluate_pareto_decision(base, t2_band).verdict == "REJECT_TIER2_EPSILON_BAND"

    opt = _mk_snap(q_v2=100.0)
    assert evaluate_pareto_decision(base, opt).verdict == "CONVERGED_OPTIMAL"

    t1_dom = _mk_snap(primary=PrimaryInvariantVector(p_pass=1.0, k_mut=0.95, c_branch=0.90))
    assert evaluate_pareto_decision(base, t1_dom).verdict == "ACCEPT_TIER1_DOMINANT"

    eps_dir = _mk_snap(
        secondary=SecondaryQualityVector(v_sec_hyg=0.89, v_qual=0.95, v_eff=0.85, v_ste100=0.90)
    )
    assert evaluate_pareto_decision(base, eps_dir).verdict == "ACCEPT_EPSILON_DIRECTIONAL"
    assert evaluate_pareto_decision(base, base).verdict == "REJECT_TIER2_NO_GAIN"


def test_ticket_auth_and_v3_config_helpers(tmp_path: Path) -> None:
    with pytest.raises(TicketAuthError, match="non standard"):
        strict_json_loads('{"x": NaN}')
    with pytest.raises(TicketAuthError, match="non valido"):
        strict_json_loads("{bad")

    key_p = tmp_path / "hmac.key"
    now = int(time.time())
    tkt = TensorRSIStateTicket(
        session_id="sess_cov_1",
        step_seq=1,
        phase="INTAKE",
        iteration=0,
        intent_track="CODE_TRACK",
        issued_at=now,
        ttl_seconds=120,
        baseline_state_sha256="a" * 64,
        policy_cell_hash="b" * 64,
        prev_ticket_sha256="0" * 64,
        nonce_hex="1" * 16,
    )
    raw_t, st = commit_session_ticket(tmp_path, tkt, {"extra": 1}, key_path=key_p)
    assert st["active_step_seq"] == 1
    vt, vst = load_verified_session_state(raw_t, tmp_path, key_path=key_p, now_ts=now + 5)
    assert vt.session_id == "sess_cov_1"
    assert vst["extra"] == 1
    seed_a = derive_hmac_seed_int("dom", key_path=key_p)
    seed_b = derive_hmac_seed_int("dom", key_path=key_p)
    seed_other = derive_hmac_seed_int("other", key_path=key_p)
    assert seed_a == seed_b
    assert seed_a != seed_other

    with pytest.raises(TicketAuthError, match="skew"):
        verify_ticket_signature(raw_t, key_path=key_p, now_ts=now - 100)
    with pytest.raises(TicketAuthError, match="TTL"):
        verify_ticket_signature(raw_t, key_path=key_p, now_ts=now + 500)
    with pytest.raises(TicketAuthError, match="fallita"):
        verify_ticket_signature(raw_t[:-1] + ("0" if raw_t[-1] != "0" else "1"), key_path=key_p)


def test_v3_config_profiles_and_acs_helpers(tmp_path: Path) -> None:
    assert load_tensor_v3_config(None)["profiles"]["code_rsi"]["profile_id"] == "P2"
    assert resolve_profile_for_track("OPTIMIZATION") == "refactor_rsi"
    assert resolve_profile_for_track("DOC_SPEC") == "spec_rsi"
    assert "NEON" in get_model_tier_maps()[1]

    cfg_p = tmp_path / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(
        json.dumps(
            {
                "profile_aliases": {"generation": "gen"},
                "autonomous_context_shield": {"z1_steps": 10},
                "profiles": {"gen": {"autonomous_context_shield": {"z2_steps": 20}}},
            }
        ),
        encoding="utf-8",
    )
    doc = _read_saturation_thresholds_doc(tmp_path, True)
    assert doc is not None
    merged = _extract_merged_acs_section(doc)
    out_cfg = {"z1_steps": 5, "z2_steps": 10, "z3_steps": 15}
    _apply_nonneg_int_fields(out_cfg, merged, (("z1_steps", "z1_steps"), ("z2_steps", "z2_steps")))
    assert _resolve_acs_fallback_steps(out_cfg, {"z1": 9})["z1"] == 9
    assert _resolve_acs_fallback_steps(out_cfg, None)["z2"] == 20


def test_schema_helpers_session_active_ledger_and_reparse_errors(tmp_path: Path) -> None:
    tkt = SimpleNamespace(
        session_id="s2",
        issued_at=100,
        ttl_seconds=50,
        step_seq=2,
        baseline_state_sha256="b1",
        policy_cell_hash="p1",
    )
    missing_st = tmp_path / "missing_st.json"
    with pytest.raises(RuntimeError, match="assente"):
        validate_session_record(missing_st, tkt, "sha", False, False, 110, json.loads, RuntimeError)
    closed_st = tmp_path / "closed_st.json"
    closed_st.write_text(json.dumps({"closed": True}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="chiusa"):
        validate_session_record(closed_st, tkt, "sha", False, False, 110, json.loads, RuntimeError)
    replay_st = tmp_path / "replay_st.json"
    replay_st.write_text(
        json.dumps({"closed": False, "active_step_seq": 1, "active_ticket_sha256": "other"}),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="REPLAY"):
        validate_session_record(replay_st, tkt, "sha", False, False, 110, json.loads, RuntimeError)
    alt_st = tmp_path / "alt_st.json"
    alt_st.write_text(
        json.dumps(
            {
                "closed": False,
                "active_step_seq": 2,
                "active_ticket_sha256": "sha",
                "baseline_state_sha256": "WRONG",
                "policy_cell_hash": "p1",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="alterati"):
        validate_session_record(alt_st, tkt, "sha", False, False, 110, json.loads, RuntimeError)


def test_schema_helpers_active_ledger_cand_reparse_and_conservation(tmp_path: Path) -> None:
    bad_act = tmp_path / "bad_act.json"
    bad_act.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(RuntimeError, match="corrotto"):
        parse_verified_active_file(
            bad_act, None, False, lambda *a: None, lambda *a, **k: None, json.loads, RuntimeError
        )
    list_act = tmp_path / "list_act.json"
    list_act.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(RuntimeError, match="oggetto JSON"):
        parse_verified_active_file(
            list_act, None, False, lambda *a: None, lambda *a, **k: None, json.loads, RuntimeError
        )
    ok_act = tmp_path / "ok_act.json"
    ok_act.write_text(
        json.dumps({"expires_at": int(time.time()) + 300, "accepted": False}), encoding="utf-8"
    )
    assert (
        parse_verified_active_file(
            ok_act, None, False, lambda *a: None, lambda *a, **k: None, json.loads, RuntimeError
        )
        is not None
    )

    led = tmp_path / "ledger.jsonl"
    led.write_text('{"record_hash": "abc123"}\n', encoding="utf-8")
    assert (
        next_ledger_prev_hash(led, lambda _p: {"record_hash": "abc123"}, RuntimeError) == "abc123"
    )
    with pytest.raises(RuntimeError, match="CORRUPT"):
        next_ledger_prev_hash(led, lambda _p: {"record_hash": ""}, RuntimeError)

    cand_dir = tmp_path / "cand_r"
    (cand_dir / "sub").mkdir(parents=True)
    (cand_dir / "a.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Sottodirectory"):
        scan_cand_tree(cand_dir, (), lambda p: p.name == "sub", lambda s: s)
    with pytest.raises(ValueError, match="File candidato"):
        scan_cand_tree(cand_dir, (), lambda p: p.name == "a.py", lambda s: s)

    assert check_conservation_invariants(
        {"tests_total": 10}, {"tests_total": 5}, approved_reduction=True
    ) == (
        True,
        (),
    )
    ok_d, dropped = check_conservation_invariants({"tests_total": 10}, {"tests_total": 5})
    assert ok_d is False
    assert "tests_total:10->5" in dropped
