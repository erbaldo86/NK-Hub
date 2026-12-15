# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per S-OMEGA TokenBroker (Tier-B/Z2 e Tier-C 9-proofs CLI).
Modulo: tests/test_g1_somega_integration.py (C-073, C-074, C-080).
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from _internal.nk_common.command_ledger import sign_report_payload, verify_command_ledger, verify_report_payload
from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.oracle_lock import write_oracle_lock_manifest
from _internal.nk_common.session_grant_store import issue_session_grant, record_deferred_z2_latch, sign_l0_gate_payload, verify_session_grant
from _internal.nk_sovereign_mcp import rpc_transport as mcp_rt, token_broker as mcp_tb
from _internal.win32_2pc_engine import governance_auth as gov_auth
from tests.conftest import load_nk_script_module
from tests.test_g1_integration import (
    _fast_link_or_copy,
    _g1_env,  # noqa: F401
    _make_g1_repo,
    _mint_lane_slot,
    _tier_c_tpl_module,  # noqa: F401
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]


@pytest.mark.integration
def test_g1_int_somega_token_broker_tier_b_and_z2_latch_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-073][C-074][C-080] E2E TokenBroker Tier-B 6-proofs, command ledger, session grant decrement e Z2 flush."""
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    repo = _make_g1_repo(tmp_path, "somega_broker_e2e")
    handoff_stub = repo / "scripts" / "nk_session_handoff.py"
    handoff_stub.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    tp_f = tmp_path / "tp_broker_e2e.jsonl"
    tp_f.write_text('{"source": "USER", "content": "ok"}\n', encoding="utf-8")
    (repo / "tests" / "test_tierb.py").write_text("def test_tb() -> None:\n    assert False\n", encoding="utf-8")
    olock_p = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(olock_p, repo / "tests", _hash_target_files(repo / "tests", exclude_paths={olock_p.resolve()}))

    stg_lane = repo / ".staging" / "lanes" / "lane_brk"
    (stg_lane / "tests").mkdir(parents=True)
    (stg_lane / "tests" / "test_tierb.py").write_text("def test_tb() -> None:\n    assert True\n", encoding="utf-8")
    stg_sha = compute_staging_manifest_sha256(stg_lane, exclude_lanes=False)
    cid = "cid_broker_e2e"
    register_lane(repo, "lane_brk", cid, base_repo_seq=0)
    (Path(os.environ["NK_HOOKS_TEMP_DIR"]) / f"l0_gate_{cid}.json").write_text(json.dumps(sign_l0_gate_payload({"brief_id": "IB-20261201-E2E001"}, repo_root=repo, conv_id=cid, key_path=_g1_env["grant"])), encoding="utf-8")
    _mint_lane_slot(repo, "lane_brk", _g1_env["ts"])
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_brk.json"
    slot_d = json.loads(slot_p.read_text(encoding="utf-8"))
    slot_d.pop("hmac_sha256", None)
    slot_d.update({"conv_id": cid, "strict_verified": True})
    slot_d["hmac_sha256"] = hmac.new(_g1_env["ts"].read_bytes().strip(), canonical_json_bytes(slot_d), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(slot_d), encoding="utf-8")

    issue_session_grant(repo, cid, "a" * 64, "b" * 64, scope_prefixes=("tests/",), max_promotions=3, allowed_tier="TIER_B_ONLY", key_path=_g1_env["grant"], l0_brief_id="IB-20261201-E2E001")
    dast_rep = sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 0, "sandbox_cleaned": True, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=_g1_env["rep"])
    rsi_rep = sign_report_payload("rsi", {"status": "CONVERGED_OPTIMAL", "certification_tier": "CERTIFIED_PASS", "passed": True, "g_hard": 1, "q_v2": 100.0}, repo, stg_sha, key_path=_g1_env["rep"])
    latch_p = record_deferred_z2_latch(repo, str(tp_f), cid, "M-BRK", 2, str(handoff_stub), key_path=_g1_env["grant"])

    dry = mcp_tb.TokenBroker.evaluate_and_promote(repo, cid, lane_id="lane_brk", dast_report=dast_rep, rsi_report=rsi_rep, dry_run=True, grant_key_path=_g1_env["grant"], report_key_path=_g1_env["rep"])
    res = mcp_tb.TokenBroker.evaluate_and_promote(repo, cid, lane_id="lane_brk", milestone="S-OMEGA-BRK", dast_report=dast_rep, rsi_report=rsi_rep, dry_run=False, grant_key_path=_g1_env["grant"], gov_key_path=_g1_env["gov"], report_key_path=_g1_env["rep"])
    ok_sig, _ = verify_report_payload("mcp", res, repo, stg_sha, key_path=_g1_env["rep"])
    led_v = verify_command_ledger(repo, key_path=_g1_env["rep"])
    gr_after = verify_session_grant(repo, cid, key_path=_g1_env["grant"])
    promo_out = (res.get("details") or {}).get("promote_result") or {}
    assert (dry["status"], dry["reason"], res["status"], ok_sig) == ("OK", "dry_run_6_proofs_passed", "OK", True)
    assert (led_v["valid"], led_v["entries_count"] >= 1, gr_after["remaining_promotions"], latch_p.exists(), "oracle_lock.json" in promo_out.get("refrozen_locks", [])) == (True, True, 2, False, True)


@pytest.mark.integration
def test_g1_int_somega_tier_c_9proofs_and_cli_stdin_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _g1_env: Dict[str, Path], _tier_c_tpl_module: tuple[Path, Dict[str, str]],
) -> None:
    """[C-073][C-074][C-080] E2E TokenBroker Tier-C 9-proofs dry-run e _resolve_promote_cli_auth_opts via stdin."""
    repo = _make_g1_repo(tmp_path, "tc9_repo")
    (repo / ".staging" / "lanes" / "l_tc9" / "tests").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc9" / "tests" / "test_demo.py").write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l_tc9" / ".agents").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc9" / ".agents" / "AGENTS.md").write_text("# Tier C\n", encoding="utf-8")
    tpl_root, _ = _tier_c_tpl_module
    shutil.copytree(tpl_root, repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    register_lane(repo, "l_tc9", "cid_tc9", base_repo_seq=0)
    (Path(os.environ["NK_HOOKS_TEMP_DIR"]) / "l0_gate_cid_tc9.json").write_text(json.dumps(sign_l0_gate_payload({"brief_id": "IB-20261201-ABC001"}, repo_root=repo, conv_id="cid_tc9", key_path=_g1_env["grant"])), encoding="utf-8")
    stg_sha = _mint_lane_slot(repo, "l_tc9", _g1_env["ts"])
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "l_tc9.json"
    slot_d = json.loads(slot_p.read_text(encoding="utf-8"))
    slot_d.pop("hmac_sha256", None)
    slot_d.update({"conv_id": "cid_tc9", "strict_verified": True})
    slot_d["hmac_sha256"] = hmac.new(_g1_env["ts"].read_bytes().strip(), canonical_json_bytes(slot_d), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(slot_d), encoding="utf-8")
    issue_session_grant(repo, "cid_tc9", "a" * 64, "a" * 64, scope_prefixes=("tests/", ".agents/"), allowed_tier="TIER_ALL", max_promotions=5, key_path=_g1_env["grant"], l0_brief_id="IB-20261201-ABC001")
    dast = sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=_g1_env["rep"])
    rsi = sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=_g1_env["rep"])
    tc_dry = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_tc9", lane_id="l_tc9", dast_report=dast, rsi_report=rsi, dry_run=True, grant_key_path=_g1_env["grant"], report_key_path=_g1_env["rep"])

    eph_tok = gov_auth.mint_bound_ephemeral_token("TierB CLI", "cid_tc9", stg_sha, key_path=_g1_env["gov"])
    w2_cli = load_nk_script_module("win32_2pc_engine")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"token": eph_tok, "conv_id": "cid_tc9", "sandbox_report": dast})))
    cli_opts = w2_cli._resolve_promote_cli_auth_opts(SimpleNamespace(broker_promote_stdin=True, governance_token=None, allow_governance_override=True, override_reason="TierB CLI", sandbox_report=None))
    wk_out = io.StringIO()
    wk_rc = mcp_rt.run_broker_worker_dispatch(in_stream=io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "cid_tc9", "lane_id": "l_missing", "dast_report": dast, "rsi_report": rsi, "dry_run": True})), out_stream=wk_out)
    assert (tc_dry["status"], tc_dry["tier"], tc_dry["reason"], cli_opts[0], cli_opts[4]) == ("OK", "TIER_C", "dry_run_9_proofs_passed", False, True)
    assert (wk_rc, "status" in json.loads(wk_out.getvalue())) == (0, True)
