# -*- coding: utf-8 -*-
"""Fast branch coverage tests for nk_transcript_tools evidence FSM, CLI, oracle & grounding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.conftest import call_script_main_captured
import _internal.nk_transcript_tools as ntt
from _internal.nk_common.command_ledger import sign_report_payload
from _internal.nk_transcript_tools import evidence_fsm as ef
from _internal.nk_transcript_tools import locate_and_compliance as lc
from _internal.nk_transcript_tools import oracle_and_grounding as og

pytestmark = pytest.mark.fast


@pytest.fixture(autouse=True)
def _isolate_transcript_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_jsonl(path: Path, records: List[Dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_strip_claims_read_file_and_exit_code_extraction() -> None:
    cleaned = ef._strip_claim_code_spans("ok `100% PASS` ```EXIT 0``` real")
    assert "100% PASS" not in cleaned
    assert "EXIT 0" not in cleaned
    assert ef.is_read_file_output("anything", correlated_tool="read_file") is True
    assert ef.is_read_file_output("") is False
    assert ef.is_read_file_output("Showing lines 1-10 of 20\nhello") is True
    assert ef.is_read_file_output("File Path: `file:///x.py`") is True
    assert ef.extract_command_exit_code("The command exited with code 0", "run_command") == 0
    assert ef.extract_command_exit_code('{"exit_code": 2}', "") == 2
    assert ef.extract_command_exit_code("process exited with code -1", "run_command") == -1
    assert ef.extract_command_exit_code("exited with code 0", "read_file") is None
    assert ef.extract_command_exit_code("no exit code here", "run_command") is None


def test_classify_targets_and_sovereign_mcp_detection() -> None:
    assert ef._classify_command_targets("python -m pytest tests/") == ["pytest"]
    assert ef._classify_command_targets("echo hi") == ["general_cmd"]
    assert ef._is_sovereign_mcp_event("mcp_nk-sovereign-mcp_nk_verify_nvme", {}) is True
    assert ef._is_sovereign_mcp_event("call_mcp_tool", {"ServerName": "nk-sovereign-mcp"}) is True
    assert ef._is_sovereign_mcp_event("call_mcp_tool", {"server": "other"}) is False
    assert ef._is_sovereign_mcp_event("run_command", {}) is False
    assert (
        ef._extract_invoked_mcp_tool("call_mcp_tool", {"ToolName": "nk_verify_nvme"})
        == "nk_verify_nvme"
    )
    assert (
        ef._extract_invoked_mcp_tool("mcp_nk-sovereign-mcp_nk_tensor_rsi_step", {})
        == "nk_tensor_rsi_step"
    )
    assert ef._extract_invoked_mcp_tool("call_mcp_tool", {}) == ""


def test_extract_mcp_receipt_and_classify_mcp_targets() -> None:
    assert ef._extract_mcp_receipt_json("") is None
    assert ef._unwrap_mcp_payload([1, 2]) is None
    direct = ef._extract_mcp_receipt_json('{"tool_name": "nk_verify_nvme", "status": "OK"}')
    assert direct == {"tool_name": "nk_verify_nvme", "status": "OK"}

    wrapped = json.dumps(
        {"content": [{"text": 'prefix {"report_signature": "sig", "status": "OK"} tail'}]}
    )
    assert ef._extract_mcp_receipt_json(wrapped)["report_signature"] == "sig"

    embedded = 'noise {"a": 1} more {"report_signature": "s2", "tool_name": "pytest"} end'
    assert ef._extract_mcp_receipt_json(embedded)["report_signature"] == "s2"
    assert ef._extract_mcp_receipt_json("not json at all") is None

    assert ef._classify_mcp_targets(
        {"tool_name": "nk_verify_nvme", "details": {"action": "ast_guard"}}, "", {}
    ) == ["ast_guard_validator"]
    assert ef._classify_mcp_targets({"tool_name": "nk_promote_and_refreeze"}, "", {}) == [
        "win32_2pc_engine"
    ]
    assert ef._classify_mcp_targets({"tool_name": "pytest"}, "", {}) == ["pytest"]
    assert ef._classify_mcp_targets(None, "", {}) == ["sovereign_mcp"]


def test_receipt_unverified_detection_and_target_recording() -> None:
    assert ef._mapping_has_unverified("not_a_map") is False
    assert ef._mapping_has_unverified({"has_unverified_evidence": True}) is True
    assert ef._mapping_has_unverified({"status": "PASS_WITH_UNVERIFIED"}) is True
    assert ef._mapping_has_unverified({"unverified_probes": ["p1"]}) is True
    assert ef._mapping_has_unverified({"passed": None, "status": "OK"}) is True
    assert ef._mapping_has_unverified({"passed": None, "status": "FAIL"}) is False
    assert ef._receipt_has_unverified(None) is False
    assert (
        ef._receipt_has_unverified({"details": {"probes": {"dast": {"status": "UNVERIFIED"}}}})
        is True
    )
    assert (
        ef._receipt_has_unverified({"details": {"result": {"status": "OK", "passed": True}}})
        is False
    )

    states: Dict[str, Dict[str, Any]] = {}
    ef._record_target_outcome(
        states, ["pytest"], failed=False, exit_code=0, pass_false=False, has_unverified=True
    )
    ef._record_target_outcome(states, ["pytest"], failed=True, exit_code=1, pass_false=True)
    assert states["pytest"]["runs"] == 2
    assert states["pytest"]["unresolved_failure"] is True
    assert states["pytest"]["unresolved_pass_false"] is True


def test_sovereign_mcp_hmac_validation_and_evidence_fsm(tmp_path: Path) -> None:
    ws = tmp_path / "ev_ws"
    ws.mkdir()
    signed_ok = sign_report_payload(
        "mcp",
        {
            "tool_name": "nk_verify_nvme",
            "status": "OK",
            "exit_code": 0,
            "passed": True,
            "details": {"action": "pytest_isolated"},
        },
        ws,
        "",
    )
    tr_ok = _write_jsonl(
        ws / "tr_ok.jsonl",
        [
            {"type": "USER_INPUT", "content": "verify"},
            {
                "source": "MODEL",
                "tool_calls": [
                    {"id": "c1", "name": "mcp_nk-sovereign-mcp_nk_verify_nvme", "args": {}}
                ],
            },
            {"type": "TOOL_RESULT", "tool_call_id": "c1", "output": json.dumps(signed_ok)},
            {"source": "MODEL", "content": "All tests passed! 100% PASS"},
        ],
    )
    res_ok, code_ok = ef.check_evidence(tr_ok, repo_root=ws)
    assert (code_ok, res_ok["passed"], res_ok["verified_exit_zero"]) == (0, True, True)

    tampered = {**signed_ok, "exit_code": 2}
    tr_bad = _write_jsonl(
        ws / "tr_bad.jsonl",
        [
            {"type": "USER_INPUT", "content": "verify"},
            {
                "source": "MODEL",
                "tool_calls": [
                    {"id": "c1", "name": "mcp_nk-sovereign-mcp_nk_verify_nvme", "args": {}}
                ],
            },
            {"type": "TOOL_RESULT", "tool_call_id": "c1", "output": json.dumps(tampered)},
            {"source": "MODEL", "content": "100% PASS"},
        ],
    )
    res_bad, code_bad = ef.check_evidence(tr_bad, repo_root=ws)
    assert (code_bad, res_bad["passed"], res_bad["last_command_failed"]) == (1, False, True)

    tr_cmd = _write_jsonl(
        ws / "tr_cmd.jsonl",
        [
            {"type": "USER_INPUT", "content": "run"},
            {
                "source": "MODEL",
                "tool_calls": [
                    {"id": "c2", "name": "run_command", "args": {"CommandLine": "pytest"}}
                ],
            },
            {
                "type": "TOOL_RESULT",
                "tool_call_id": "c2",
                "output": "Command exited with code 0\nstatus: PASS_WITH_UNVERIFIED",
            },
            {"source": "MODEL", "content": "all tests passed"},
        ],
    )
    res_unv, code_unv = ef.check_evidence(tr_cmd, repo_root=ws)
    assert (code_unv, res_unv["has_unverified_evidence"]) == (1, True)

    res_none, code_none = ef.check_evidence(None, message="Regular status update", repo_root=ws)
    assert (code_none, res_none["passed"]) == (0, True)

    tr_nonver = _write_jsonl(
        ws / "tr_nonver.jsonl",
        [
            {
                "source": "MODEL",
                "tool_calls": [
                    {"id": "c3", "name": "mcp_nk-sovereign-mcp_nk_preflight_status", "args": {}}
                ],
            },
            {"type": "TOOL_RESULT", "tool_call_id": "c3", "output": "not json"},
        ],
    )
    res_nv, code_nv = ef.check_evidence(tr_nonver, message="100% PASS", repo_root=ws)
    assert (code_nv, res_nv["passed"]) == (1, False)


def test_ears_prompt_cli_paths_and_subcommands(tmp_path: Path) -> None:
    assert ntt.lint_ears_requirements("")["passed"] is False
    ears_ok = ntt.lint_ears_requirements(
        "# Requisiti\n"
        "- R1: QUANDO arriva una richiesta IL SISTEMA DEVE validarla.\n"
        "- R2: SE fallisce IL SISTEMA DEVE loggare.\n"
    )
    assert (ears_ok["passed"], ears_ok["valid_count"]) == (True, 2)
    ears_bad = ntt.lint_ears_requirements("- R1: Qualcosa senza vincolo formale.\n")
    assert ears_bad["passed"] is False

    ws = tmp_path / "ntt_ws"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_a.py").write_text("def test_x():\n    assert 2 == 2\n", encoding="utf-8")
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "real_mod.py").write_text("X = 1\n", encoding="utf-8")
    lock_p = ws / "nk_tracking" / "oracle_lock.json"

    rc_frz, out_frz, _ = call_script_main_captured(
        ntt,
        [
            "oracle-lock",
            "freeze",
            "--root",
            str(ws),
            "--target",
            "tests",
            "--lock-file",
            str(lock_p),
        ],
    )
    assert (rc_frz, json.loads(out_frz)["passed"]) == (0, True)

    rc_ver, out_ver, _ = call_script_main_captured(
        ntt, ["oracle-lock", "verify", "--root", str(ws), "--lock-file", str(lock_p)]
    )
    assert (rc_ver, json.loads(out_ver)["passed"]) == (0, True)

    rc_cnf, out_cnf, _ = call_script_main_captured(
        ntt,
        [
            "report-conflict",
            "--root",
            str(ws),
            "--test-a",
            "t1",
            "--test-b",
            "t2",
            "--reason",
            "clash",
            "--lane-id",
            "l1",
        ],
    )
    assert (rc_cnf, json.loads(out_cnf)["status"]) == (0, "HALT_EPISTEMIC_CONFLICT")

    rc_ears, out_ears, _ = call_script_main_captured(
        ntt, ["lint-ears", "--text", "IL SISTEMA DEVE rispondere."]
    )
    assert (rc_ears, json.loads(out_ears)["passed"]) == (0, True)

    rc_ste, out_ste, _ = call_script_main_captured(
        ntt, ["lint-ste100", "--text", "Breve frase chiara.", "--strict"]
    )
    assert (rc_ste, json.loads(out_ste)["advisory"]) == (0, False)

    rc_lp, _, _ = call_script_main_captured(
        ntt, ["lint-prompt", "--text", "Obiettivo: verifica modulo."]
    )
    assert rc_lp in (0, 1)


def test_oracle_seal_local_grounding_and_compliance_branches(tmp_path: Path) -> None:
    ws = tmp_path / "og_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "demo_tool.py").write_text("A = 1\n", encoding="utf-8")
    gov_lock = ws / "nk_tracking" / "governance_lock.json"

    res_empty, rc_empty = og.handle_oracle_lock("freeze", ws / "nonexistent", gov_lock)
    assert (rc_empty, res_empty["passed"]) == (1, False)

    res_f, rc_f = og.handle_oracle_lock("freeze", ws / "scripts", gov_lock, manifest_only=True)
    assert (rc_f, res_f["passed"]) == (0, True)

    res_sl, rc_sl = og.handle_oracle_lock("seal-local", ws / "scripts", gov_lock)
    assert (rc_sl, res_sl["seal_verified"]) == (0, True)

    res_bad_sl, rc_bad_sl = og.handle_oracle_lock(
        "seal-local", ws / "scripts", ws / "nk_tracking" / "other.json"
    )
    assert (rc_bad_sl, res_bad_sl["passed"]) == (1, False)

    rep_ok = ws / "rep.md"
    rep_ok.write_text(
        "Intent IB-20260401-abcdef12\nUsa `scripts/demo_tool.py`.\n", encoding="utf-8"
    )
    mf = ws / "nk_genome" / "nk_registry_manifest.json"
    mf.parent.mkdir(parents=True)
    mf.write_text(json.dumps({"scripts_index": {"demo_tool.py": {}}}), encoding="utf-8")
    g_ok = og.verify_report_grounding(rep_ok, manifest_path=mf)
    assert (g_ok["passed"], g_ok["intent_brief_ids"]) == (True, ["IB-20260401-abcdef12"])
    assert og.verify_report_grounding(ws / "missing.md")["status"] == "MISSING_REPORT"

    rc_vg, out_vg, _ = call_script_main_captured(
        ntt, ["verify-grounding", "--report", str(rep_ok), "--manifest", str(mf)]
    )
    assert (rc_vg, json.loads(out_vg)["passed"]) == (0, True)


def test_locate_compliance_and_record_helpers(tmp_path: Path) -> None:
    assert og.clean_tool_path('"a/b"') == "a/b"
    assert og.clean_tool_str("'hello'") == "hello"
    assert og.extract_tool_args({"args": "{bad"}) == {}
    assert og._extract_call_id({"tool_results": [{"call_id": "cid9"}]}) == "cid9"
    assert (
        og.classify_transcript_record({"role": "ASSISTANT", "content": "Showing lines 1-5 of 10"})
        == "TOOL"
    )


def test_locate_and_compliance_cli_end_to_end(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    tr = _write_jsonl(
        brain / "conv1" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"type": "USER_INPUT", "content": "do it"},
            {
                "source": "MODEL",
                "content": "",
                "tool_calls": [{"id": "1", "name": "ask_question", "args": {}}],
            },
            {
                "source": "MODEL",
                "content": "Specchio concettuale IB-20260401-123456",
                "tool_calls": [
                    {"id": "2", "name": "manage_task", "args": {"Action": "status"}},
                    {"id": "3", "name": "manage_task", "args": {"Action": "status"}},
                    {"id": "4", "name": "send_message", "args": {"Message": "x" * 1900}},
                    {"id": "5", "name": "read_file", "args": {"Path": "missing.py"}},
                ],
            },
            {
                "type": "TOOL_RESULT",
                "tool_call_id": "5",
                "status": "ERROR",
                "output": "FileNotFoundError",
            },
        ],
    )
    rc_loc, out_loc, _ = call_script_main_captured(
        ntt, ["locate", "--conversation-id", "conv1", "--brain-dir", str(brain)]
    )
    assert (rc_loc, json.loads(out_loc)["status"]) == (0, "LOCATED")
    assert lc.locate_transcript()[1] == 2
    assert lc.locate_transcript(conversation_id="missing_c", brain_dir=brain)[1] == 2

    rc_comp, out_comp, _ = call_script_main_captured(
        ntt, ["compliance", "--conversation-id", "conv1", "--brain-dir", str(brain)]
    )
    comp = json.loads(out_comp)
    assert rc_comp == 1
    assert comp["polling_list_calls"] == 1
    assert comp["oversized_swarm_messages"] == 1
    assert comp["silent_l0_ask_question_calls"] == 1
    assert comp["blind_read_errors"] == 1
    assert lc.analyze_compliance(tmp_path / "no_tr.jsonl")["passed"] is False
    assert tr.is_file()
