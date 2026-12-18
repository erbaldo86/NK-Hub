# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: Sovereign MCP, Transcript Tools/Evidence e ACS FastGuard (C-026, C-028, C-076, C-082, C-083)."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import typing
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module

from tests.fakes.sovereign_fakes import FakeClock

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]


def _boom_os(*_a: Any, **_k: Any) -> Any:
    raise OSError("io_err")


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in ("scripts/pkg", "tests", ".agents/skills/sk", "nk_tracking/anchor", "nk_tracking/tensor_sessions/lanes", "nk_genome/configs", "nk_genome/plans", ".staging/scripts"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    return repo


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


@pytest.fixture(scope="module")
def mcp_signed_repo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Tuple[Any, Path, Path, str]]:
    """Crea una sola volta per modulo il repo MCP hardlinked con governance_lock firmato EX-06."""
    from _internal.nk_common import oracle_lock as ol

    tmp_path = tmp_path_factory.mktemp("mcp_signed_mod")
    repo = _make_g2_repo(tmp_path, "mcp_f1")
    src_scr = WORKSPACE_ROOT / "scripts"
    rels = ["nk_sovereign_mcp.py", "win32_2pc_engine.py", "_internal/__init__.py"]
    for sub in ("schemas", "_internal/nk_common", "_internal/nk_sovereign_mcp", "_internal/win32_2pc_engine"):
        if (src_scr / sub).is_dir():
            rels.extend(f"{sub}/{p.name}" for p in sorted((src_scr / sub).glob("*.py")))
    for rel in rels:
        src, dst = src_scr / rel, repo / "scripts" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    ex06 = tmp_path / "mcp_f1_ex06"
    ex06.mkdir(parents=True, exist_ok=True)
    kp = ex06 / "governance_hmac.key"
    kp.write_bytes(b"somega_mcp_secret_0123456789abcd")
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", ol.scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=kp)
    orig_lock = (repo / "nk_tracking" / "governance_lock.json").read_text(encoding="utf-8")
    mcp = load_nk_script_module("nk_sovereign_mcp")
    orig_file, orig_path, orig_meta = mcp.__file__, list(sys.path), list(sys.meta_path)
    mcp.__file__ = str(repo / "scripts" / "nk_sovereign_mcp.py")
    try:
        yield mcp, repo, kp, orig_lock
    finally:
        mcp.__file__ = orig_file
        sys.path[:] = orig_path
        sys.meta_path[:] = orig_meta


@pytest.fixture(scope="module")
def mcp_seal_tpl(mcp_signed_repo: Tuple[Any, Path, Path, str]) -> Tuple[Path, bytes]:
    """Precalcola una sola volta per modulo il sigillo EX-06 per mcp_signed_repo."""
    from _internal.nk_common import nvme_storage_guards as nsg, oracle_lock as ol

    _mcp, repo1, kp1, _orig_lock = mcp_signed_repo
    ex06_dir = kp1.parent
    prev_ex06 = os.environ.get("NK_TEST_EX06_ROOT")
    os.environ["NK_TEST_EX06_ROOT"] = str(ex06_dir)
    try:
        ol.write_governance_lock_seal(repo1, repo1 / "nk_tracking" / "governance_lock.json", key_path=kp1)
    finally:
        if prev_ex06 is None:
            os.environ.pop("NK_TEST_EX06_ROOT", None)
        else:
            os.environ["NK_TEST_EX06_ROOT"] = prev_ex06
    seal_name = f"governance_lock_{nsg.repo_path_hash12(repo1)}.hmac.json"
    return Path("seals") / seal_name, (ex06_dir / "seals" / seal_name).read_bytes()


def _sync_mcp_ex06_seal(ex06_root: Path, kp1: Path, seal_tpl: Tuple[Path, bytes]) -> Path:
    ex_kp = ex06_root / "governance_hmac.key"
    shutil.copy2(kp1, ex_kp)
    seal_rel, seal_bytes = seal_tpl
    dst_seal = ex06_root / seal_rel
    dst_seal.parent.mkdir(parents=True, exist_ok=True)
    dst_seal.write_bytes(seal_bytes)
    return ex_kp


@pytest.fixture
def mcp_broker_ws(tmp_path: Path, isolated_ex06_root: Path) -> Tuple[Path, Path, str, Dict[str, Any], Dict[str, Any]]:
    """Prepara workspace TokenBroker Tier B con slot 2PC, L0 gate, grant e report firmati."""
    from _internal import nk_sovereign_mcp as gpo
    from _internal.nk_common import command_ledger as cl_mod, lane_registry as lr, oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb

    b_repo = _make_g2_repo(tmp_path, "tb_b_deep")
    (b_repo / "tests" / "test_b.py").write_text("def test_b(): pass\n", encoding="utf-8")
    (b_repo / ".staging" / "lanes" / "la_tb" / "tests").mkdir(parents=True, exist_ok=True)
    (b_repo / ".staging" / "lanes" / "la_tb" / "tests" / "test_b.py").write_text("def test_b(): pass\n", encoding="utf-8")
    (b_repo / ".staging" / "lanes" / "la_tb" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    kp = isolated_ex06_root / "governance_hmac.key"
    kp.write_bytes(b"somega_mcp_secret_0123456789abcd")
    hk_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hk_dir.mkdir(parents=True, exist_ok=True)
    for env_k in ("NK_TENSOR_RSI_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH"):
        kp_env = Path(os.environ[env_k])
        kp_env.parent.mkdir(parents=True, exist_ok=True)
        kp_env.write_bytes(b"somega_mcp_secret_0123456789abcd")
    lr.register_lane(b_repo, "la_tb", "cid_tb", declared_write_set=["tests/test_b.py"], base_repo_seq=0)
    l0_signed = sgs.sign_l0_gate_record({"brief_id": "IB-20261212-ABCDEF", "prompt_sha256": "a" * 64}, b_repo, "cid_tb", key_path=kp)
    (hk_dir / "l0_gate_cid_tb.json").write_text(json.dumps(l0_signed), encoding="utf-8")
    sgs.issue_session_grant(b_repo, "cid_tb", "a" * 64, "b" * 64, scope_prefixes=("tests/",), max_promotions=3, key_path=kp, l0_brief_id="IB-20261212-ABCDEF")
    stg_dir = b_repo / ".staging" / "lanes" / "la_tb"
    man_sha = tb.compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=False)
    slot_body = {"conv_id": "cid_tb", "lane_id": "la_tb", "repo_hash12": gpo.repo_path_hash12(b_repo.resolve()), "accepted": True, "strict_verified": True, "staging_manifest_sha256": man_sha, "issued_at": time.time() - 5.0, "expires_at": time.time() + 600.0}
    slot_body["hmac_sha256"] = gpo.hmac.new(kp.read_bytes().strip(), gpo.canonical_json_bytes(slot_body), gpo.hashlib.sha256).hexdigest()
    stg_sha = gpo.resolve_slot_path_for_2pc(b_repo, lane_id="la_tb")
    stg_sha.parent.mkdir(parents=True, exist_ok=True)
    stg_sha.write_text(json.dumps(slot_body), encoding="utf-8")
    ol.write_oracle_lock_manifest(b_repo / "nk_tracking" / "oracle_lock.json", b_repo / "tests", ol.scan_directory_lf_hashes(b_repo / "tests"))
    ol.write_oracle_lock_manifest(b_repo / "nk_tracking" / "governance_lock.json", b_repo / "scripts", ol.scan_directory_lf_hashes(b_repo / "scripts"), sign_hmac=True, hmac_key_path=kp)
    ol.write_governance_lock_seal(b_repo, b_repo / "nk_tracking" / "governance_lock.json", key_path=kp)
    dast_rep = cl_mod.sign_report_payload("dast", {"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, b_repo, man_sha, key_path=kp)
    rsi_rep = cl_mod.sign_report_payload("rsi", {"passed": True, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "g_hard": 1, "q_v2": 100.0}, b_repo, man_sha, key_path=kp)
    return b_repo, kp, man_sha, dast_rep, rsi_rep


@pytest.fixture
def transcript_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path, Path, Path, Path]:
    """Prepara workspace transcript_tools, repo grounding, brain dir e 27 subagent dirs."""
    from _internal.nk_transcript_tools import oracle_and_grounding as og

    gr_r = _make_g2_repo(tmp_path, "gr_tt")
    (gr_r / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (gr_r / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (gr_r / "scripts" / "real_ok.py").write_text("X = 1\n", encoding="utf-8")
    for d_rel, f_rel, txt in ((".agents", "a.md", "# a\n"), (".github", "w.yml", "name: w\n"), ("nk_tracking/benchmark_suite", "b1.json", "{}"), ("nk_genome/modules", "m.md", "# m\n"), ("nk_genome/shards", "s.md", "# s\n"), ("nk_genome/configs/tensor_rsi", "t1.json", "{}")):
        (gr_r / d_rel).mkdir(parents=True, exist_ok=True)
        (gr_r / d_rel / f_rel).write_text(txt, encoding="utf-8")
    (gr_r / "nk_genome" / "G.md").write_text("# G\n", encoding="utf-8")
    (gr_r / "nk_genome" / "configs" / "saturation_thresholds.json").write_text("{}", encoding="utf-8")
    (gr_r / ".staging" / "lanes" / "lane_gr" / "scripts").mkdir(parents=True, exist_ok=True)
    (gr_r / ".staging" / "lanes" / "lane_gr" / "scripts" / "lane_m.py").write_text("Y = 1\n", encoding="utf-8")
    man_p, idx_p = gr_r / "nk_genome" / "nk_registry_manifest.json", gr_r / "nk_tracking" / "internal_integrity_index.json"
    man_p.write_text(json.dumps({"scripts_index": {"scripts/real_ok.py": {}}}), encoding="utf-8")
    idx_p.write_text(json.dumps({"files": {"_internal/x.py": "h"}, "modules": ["schemas/s.py"], "top.py": "h"}), encoding="utf-8")
    og.handle_oracle_lock("create", gr_r / "tests", gr_r / "nk_tracking" / "oracle_lock.json")
    rep_ok, rep_bad = gr_r / "rep_ok.md", gr_r / "rep_bad.md"
    rep_ok.write_text("Usa `scripts/real_ok.py` e modulo rimosso fake_ghost.py.\n", encoding="utf-8")
    rep_bad.write_text("Esegui `scripts/ghost_missing.py` e `scripts/_internal/nope.py`.\n", encoding="utf-8")
    brain_d = tmp_path / "brain_tt"
    (brain_d / "main_cid" / ".system_generated" / "logs").mkdir(parents=True)
    tp_main = brain_d / "main_cid" / ".system_generated" / "logs" / "transcript.jsonl"
    calls = [{"name": "read_file", "id": "r1", "args": "{bad"}, {"name": "manage_task", "id": "p1", "arguments": {"Action": "status"}}, {"name": "manage_task", "id": "p2", "arguments": {"Action": "status"}}, {"name": "ask_question", "id": "aq1", "arguments": {}}, {"name": "send_message", "id": "sm1", "arguments": {"Message": "x" * 1850}}, {"name": "write_file", "id": "wf1", "arguments": {"Path": "scripts/ext.py"}}, {"name": "run_command", "id": "rc1", "arguments": {"CommandLine": "python scripts/a.py && Set-Content 'NK Proget/Online/x.py' a"}}]
    _append_jsonl(tp_main, {"type": "USER_INPUT", "content": "start"})
    with open(tp_main, "a", encoding="utf-8") as fh:
        fh.write("{bad_json\n")
    _append_jsonl(tp_main, {"type": "PLANNER_RESPONSE", "content": "meta-prompt", "truncated_fields": ["content"], "tool_calls": calls}, {"type": "PLANNER_RESPONSE", "step_index": 9, "truncated_fields": ["content"], "tool_calls": [{"name": "invoke_subagent", "id": "is1", "arguments": {}}]}, {"type": "TOOL_RESULT", "tool_results": [{"call_id": "r1"}], "status": "ERROR", "output": "FileNotFoundError: missing.py"}, {"type": "TOOL_RESULT", "tool_results": [{"call_id": "r2"}], "status": "ERROR", "output": "FileNotFoundError: x.py"})
    _append_jsonl(tp_main.parent / "transcript_full.jsonl", {"type": "USER_INPUT", "content": "start"})
    with open(tp_main.parent / "transcript_full.jsonl", "a", encoding="utf-8") as fh:
        fh.write("{bad_full\n")
    _append_jsonl(tp_main.parent / "transcript_full.jsonl", {"type": "PLANNER_RESPONSE", "content": "line hydrated", "tool_calls": calls}, {"type": "PLANNER_RESPONSE", "step_index": 9, "content": "step hydrated", "tool_calls": [{"name": "invoke_subagent", "id": "is1", "arguments": {}}]})
    many_b = tmp_path / "many_brain"
    for idx_b in range(27):
        (many_b / f"d_{idx_b}" / ".system_generated" / "logs").mkdir(parents=True)
    sub_tp = many_b / "d_0" / ".system_generated" / "logs" / "transcript.jsonl"
    sub_tp.write_text(json.dumps({"type": "USER_INPUT", "content": "AGENT ROLE: subagent"}) + "\n", encoding="utf-8")
    return gr_r, man_p, rep_ok, rep_bad, brain_d, many_b, tp_main


@pytest.fixture(scope="module")
def transcript_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, Path, Path, Path, Path, Path]:
    """Versione scope=module di transcript_ws (creata 1 volta per modulo)."""
    return transcript_ws.__wrapped__(tmp_path_factory.mktemp("transcript_ws"))  # type: ignore[attr-defined]


@pytest.fixture
def acs_state_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Prepara bad_cfg, ws_ov con staging overlay, ws_srw, hub_srw, ext_srw e tp_srw."""
    bad_cfg, ws_ov = tmp_path / "bad_cfg", _make_g2_repo(tmp_path, "ws_ov")
    (bad_cfg / "nk_genome" / "configs").mkdir(parents=True)
    (bad_cfg / "nk_genome" / "configs" / "saturation_thresholds.json").write_text("{bad_json", encoding="utf-8")
    (ws_ov / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield": {"z1_tokens": 100}}', encoding="utf-8")
    stg_acs = ws_ov / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    stg_acs.parent.mkdir(parents=True)
    stg_acs.write_text('{"autonomous_context_shield": {"z1_tokens": 999}}', encoding="utf-8")
    ws_srw = tmp_path / "ws_srw"
    hub_srw = ws_srw / "NK_Hub"
    (hub_srw / "scripts").mkdir(parents=True)
    (hub_srw / ".staging").mkdir()
    ext_srw = tmp_path / "NK Proget" / "Locale" / "App"
    ext_srw.mkdir(parents=True)
    tp_srw = tmp_path / "tp_srw.jsonl"
    tp_srw.write_text("{}\n", encoding="utf-8")
    return bad_cfg, ws_ov, ws_srw, hub_srw, ext_srw, tp_srw


@pytest.fixture(scope="module")
def acs_state_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Versione scope=module di acs_state_ws."""
    tmp_path = tmp_path_factory.mktemp("acs_state")
    bad_cfg, ws_ov = tmp_path / "bad_cfg", _make_g2_repo(tmp_path, "ws_ov")
    (bad_cfg / "nk_genome" / "configs").mkdir(parents=True)
    (bad_cfg / "nk_genome" / "configs" / "saturation_thresholds.json").write_text("{bad_json", encoding="utf-8")
    (ws_ov / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield": {"z1_tokens": 100}}', encoding="utf-8")
    stg_acs = ws_ov / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    stg_acs.parent.mkdir(parents=True)
    stg_acs.write_text('{"autonomous_context_shield": {"z1_tokens": 999}}', encoding="utf-8")
    ws_srw = tmp_path / "ws_srw"
    hub_srw = ws_srw / "NK_Hub"
    (hub_srw / "scripts").mkdir(parents=True)
    (hub_srw / ".staging").mkdir()
    ext_srw = tmp_path / "NK Proget" / "Locale" / "App"
    ext_srw.mkdir(parents=True)
    tp_srw = tmp_path / "tp_srw.jsonl"
    tp_srw.write_text("{}\n", encoding="utf-8")
    return bad_cfg, ws_ov, ws_srw, hub_srw, ext_srw, tp_srw


@pytest.fixture
def acs_junc_dir(tmp_path: Path) -> Iterator[Path]:
    """Crea una directory junction Win32 temporanea per test reparse in pre_invocation_state."""
    tgt, junc = tmp_path / "c_tgt", tmp_path / "c_junc"
    tgt.mkdir()
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(tgt), str(junc))
    else:
        junc.symlink_to(tgt, target_is_directory=True)
    try:
        yield junc
    finally:
        if junc.is_symlink() or junc.exists():
            if sys.platform == "win32":
                os.rmdir(str(junc))
            else:
                junc.unlink(missing_ok=True)


@pytest.fixture(scope="module")
def z2_anchor_tpl(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, Path]:
    """Crea una sola volta per modulo il template Z2 repo_z2 e transcript di test."""
    base = tmp_path_factory.mktemp("z2_anchor_tpl")
    repo = _make_g2_repo(base, "repo_z2")
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "cid_z2").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_z2" / "session_anchor.jsonl", {"milestone_id": "NK-ACS-AUTO", "turn": 2})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "OTHER", "milestone_id": "X"}, {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-Z2", "conversation_id": "other", "turn": 4, "timestamp": "2026-11-26T11:00:00Z"})
    tp_l0 = base / "tp_l0.jsonl"
    _append_jsonl(tp_l0, {"type": "USER_INPUT", "content": "modifica scripts/a.py"})
    tp_prev = base / "tp_prev_l0.jsonl"
    _append_jsonl(tp_prev, {"type": "USER_INPUT", "content": "modifica scripts/z.py"}, {"type": "USER_INPUT", "content": "procedi"})
    return repo, tp_l0, tp_prev


@pytest.fixture
def z2_anchor_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path, Path]:
    """Prepara workspace Z2 anchors, L0 HMAC gate, session_anchor e transcript per rinnovo grant."""
    repo = _make_g2_repo(tmp_path, "repo_z2")
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    hooks_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_dir.mkdir(parents=True, exist_ok=True)
    l0_key_p = Path(os.environ["NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"])
    l0_key_p.parent.mkdir(parents=True, exist_ok=True)
    l0_key_p.write_bytes(b"z" * 32)
    sg_key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    sg_key_p.parent.mkdir(parents=True, exist_ok=True)
    sg_key_p.write_bytes(b"z" * 32)
    (repo / "nk_tracking" / "sessions" / "cid_z2").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_z2" / "session_anchor.jsonl", {"milestone_id": "NK-ACS-AUTO", "turn": 2})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "OTHER", "milestone_id": "X"}, {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-Z2", "conversation_id": "other", "turn": 4, "timestamp": "2026-11-26T11:00:00Z"})
    tp_l0 = tmp_path / "tp_l0.jsonl"
    _append_jsonl(tp_l0, {"type": "USER_INPUT", "content": "modifica scripts/a.py"})
    tp_prev = tmp_path / "tp_prev_l0.jsonl"
    _append_jsonl(tp_prev, {"type": "USER_INPUT", "content": "modifica scripts/z.py"}, {"type": "USER_INPUT", "content": "procedi"})
    return repo, hooks_dir, l0_key_p, tp_l0, tp_prev


@pytest.fixture
def z2_anchor_mut_ws(tmp_path: Path, z2_anchor_tpl: Tuple[Path, Path, Path]) -> Tuple[Path, Path, Path, Path, Path]:
    """Clona dal template repo Z2 e prepara chiavi HMAC isolate per-test."""
    repo_tpl, tp_l0, tp_prev = z2_anchor_tpl
    repo = tmp_path / "repo_z2"
    shutil.copytree(repo_tpl, repo)
    hooks_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_dir.mkdir(parents=True, exist_ok=True)
    l0_key_p = Path(os.environ["NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"])
    l0_key_p.parent.mkdir(parents=True, exist_ok=True)
    l0_key_p.write_bytes(b"z" * 32)
    sg_key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    sg_key_p.parent.mkdir(parents=True, exist_ok=True)
    sg_key_p.write_bytes(b"z" * 32)
    return repo, hooks_dir, l0_key_p, tp_l0, tp_prev


def test_g2_fast_mcp_framing_and_tcb_integrity(
    mcp_signed_repo: Tuple[Any, Path, Path, str], mcp_seal_tpl: Tuple[Path, bytes], isolated_ex06_root: Path,
) -> None:
    """[C-076][C-082] Verify nk_sovereign_mcp framing, TCB self-integrity, EX-06 key, and RPC I/O."""
    from _internal.nk_common import oracle_lock as ol

    mcp, repo1, kp1, orig_lock = mcp_signed_repo
    ex_kp = _sync_mcp_ex06_seal(isolated_ex06_root, kp1, mcp_seal_tpl)
    lock_p = repo1 / "nk_tracking" / "governance_lock.json"
    finder = mcp._AntiStagingFinder()
    err_flags = []
    for fn_call in (lambda: finder.find_spec("evil", [str(repo1 / ".staging")]), lambda: json.loads('{"a":1,"a":2}', object_pairs_hook=mcp._no_dup_hook), lambda: mcp._verify_self_integrity(repo1, repo1 / ".staging"), lambda: mcp._parse_cl_header_val(b"0"), lambda: mcp._read_lsp_headers(io.BytesIO(b""), b"X-Hdr: 1"), lambda: mcp._read_exact_body(io.BytesIO(b"{bad"), 4)):
        with pytest.raises((ImportError, ValueError, RuntimeError, EOFError, mcp._RpcFramingError)):
            fn_call()
        err_flags.append(True)

    cl_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
    in_buf = io.BytesIO(f"Content-Length: {len(cl_body)}\r\nX-Hdr: 1\r\n\r\n".encode("ascii") + cl_body + b'{"jsonrpc":"2.0","id":2}\n')
    out_w = io.BytesIO()
    m1, f1 = mcp._read_rpc_message(in_stream=SimpleNamespace(buffer=in_buf))
    m2, f2 = mcp._read_rpc_message(in_stream=SimpleNamespace(buffer=in_buf))
    m3, f3 = mcp._read_rpc_message(in_stream=SimpleNamespace(buffer=in_buf))
    mcp._write_rpc_message({"ok": True}, True, out_stream=SimpleNamespace(buffer=out_w))

    try:
        mcp._verify_self_integrity(repo1, repo1 / "scripts")
        lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "bad"}), encoding="utf-8")
        with pytest.raises(RuntimeError, match="combined_sha256"):
            mcp._load_gov_lock_files(repo1)
        ol.write_oracle_lock_manifest(lock_p, repo1 / "scripts", {r: ol.compute_lf_sha256(repo1 / "scripts" / r) for r in mcp._REQUIRED_LOCK_FILES}, sign_hmac=True, hmac_key_path=ex_kp)
        with pytest.raises(RuntimeError, match="C4_UNTRACKED_TCB_FILE"):
            mcp._verify_self_integrity(repo1, repo1 / "scripts")
    finally:
        lock_p.write_text(orig_lock, encoding="utf-8")
        _sync_mcp_ex06_seal(isolated_ex06_root, kp1, mcp_seal_tpl)

    assert (mcp._is_staging_path(repo1 / ".staging" / "x.py"), mcp._is_staging_path("")) == (True, False)
    assert (finder.find_spec("json", None), mcp._has_reparse_chain(Path(""))) == (None, True)
    assert (err_flags == [True] * 6, m1["id"], f1, m2["id"], f2) == (True, 1, True, 2, False)
    assert (m3, f3, b"Content-Length:" in out_w.getvalue()) == (None, False, True)


def test_g2_fast_mcp_rpc_loop_and_cli_main(
    mcp_signed_repo: Tuple[Any, Path, Path, str], mcp_seal_tpl: Tuple[Path, bytes], isolated_ex06_root: Path, tmp_path: Path,
) -> None:
    """[C-076][C-082] Verify nk_sovereign_mcp RPC handlers and main CLI loop."""
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    mcp, repo1, kp1, _orig_lock = mcp_signed_repo
    _sync_mcp_ex06_seal(isolated_ex06_root, kp1, mcp_seal_tpl)
    out_buf = io.BytesIO()
    rc_ok = mcp.main(["--repo-root", str(repo1)], in_stream=SimpleNamespace(buffer=io.BytesIO(b'bad_frame\n{"jsonrpc":"2.0","id":9,"method":"ping"}\n')), out_stream=SimpleNamespace(buffer=out_buf), err_stream=io.StringIO())
    rc_bad = mcp.main(["--repo-root", str(tmp_path / "missing_repo")], err_stream=io.StringIO())
    main_lines = list(map(json.loads, out_buf.getvalue().decode("utf-8").strip().splitlines()))
    r_inval = mcp._handle_rpc_request({"id": 1, "method": 123}, repo1, SimpleNamespace(), SimpleNamespace())
    r_init = mcp._handle_rpc_request({"id": 1, "method": "initialize", "params": {}}, repo1, hc, he)
    r_call = mcp._handle_rpc_request({"id": 4, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "c_rpc"}}}, repo1, hc, he)
    assert (r_inval["error"]["code"], r_init["result"]["serverInfo"]["name"]) == (-32600, "nk-sovereign-mcp")
    assert mcp._handle_rpc_request({"id": 2, "method": "ping"}, repo1, hc, he)["result"] == {}
    assert mcp._handle_rpc_request({"method": "notifications/initialized"}, repo1, hc, he) is None
    assert mcp._handle_rpc_request({"id": 3, "method": "nope"}, repo1, hc, he)["error"]["code"] == -32601
    assert (r_call["result"]["structuredContent"]["status"], rc_ok, rc_bad, main_lines[0]["error"]["code"], main_lines[1]["id"]) == ("OK", 0, 1, -32700, 9)


def test_g2_fast_mcp_diagnose_lock_and_seqlock(
    mcp_signed_repo: Tuple[Any, Path, Path, str], mcp_seal_tpl: Tuple[Path, bytes], isolated_ex06_root: Path,
) -> None:
    """[C-076][C-082] Verify nk_sovereign_mcp diagnose-lock, CT seqlock retry, and broker worker paths."""
    mcp, repo1, kp1, orig_lock = mcp_signed_repo
    _sync_mcp_ex06_seal(isolated_ex06_root, kp1, mcp_seal_tpl)
    lock_p = repo1 / "nk_tracking" / "governance_lock.json"
    ct_dir = Path(os.environ["NK_COMMIT_TRAIN_DIR"])
    head_seq_d = ct_dir / hashlib.sha256(os.path.realpath(str(repo1.resolve())).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
    head_seq_d.mkdir(parents=True, exist_ok=True)
    (head_seq_d / "head.json").write_text(json.dumps({"seqlock_writing": True, "seqlock_seq": 3}), encoding="utf-8")

    try:
        diag_ok_rc, diag_ok = mcp._diagnose_gov_lock(repo1, repo1 / "scripts")
        extra_f = repo1 / "scripts" / "extra_untracked.py"
        extra_f.write_text("X = 1\n", encoding="utf-8")
        diag_extra_rc, diag_extra = mcp._diagnose_gov_lock(repo1, repo1 / "scripts")
        extra_f.unlink()
        lock_p.write_text("{bad", encoding="utf-8")
        diag_bad_rc, diag_bad = mcp._diagnose_gov_lock(repo1, repo1 / "scripts")
        lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "0" * 64, "hmac_required": True}), encoding="utf-8")
        with pytest.raises(RuntimeError):
            mcp._load_gov_lock_files(repo1)
    finally:
        lock_p.write_text(orig_lock, encoding="utf-8")
        _sync_mcp_ex06_seal(isolated_ex06_root, kp1, mcp_seal_tpl)

    seq_w = mcp._is_ct_seqlock_writing_stdlib(repo1)
    (head_seq_d / "head.json").write_text("{bad", encoding="utf-8")
    seq_bad = mcp._is_ct_seqlock_writing_stdlib(repo1)
    with pytest.raises(ValueError, match="boom"):
        mcp._run_with_seqlock_retry(repo1, lambda: (_ for _ in ()).throw(ValueError("boom")))
    diag_out = io.StringIO()
    rc_diag_cli = mcp.main(["--repo-root", str(repo1), "--diagnose-lock"], out_stream=diag_out, err_stream=io.StringIO())
    rc_unsafe_w = mcp._run_broker_worker(repo1, repo1 / ".staging", out_stream=io.StringIO())
    rc_bad_w = mcp._run_broker_worker(repo1, repo1 / "scripts", in_stream=io.StringIO("not_json"), out_stream=io.StringIO())
    assert (diag_ok_rc, diag_ok["status"], diag_extra_rc, bool(diag_extra["untracked"])) == (0, "OK", 1, True)
    assert (diag_bad_rc, diag_bad["status"]) == (1, "DEGRADED_RECOVERY_MODE")
    assert (seq_w, seq_bad, rc_diag_cli, json.loads(diag_out.getvalue())["status"]) == (True, False, 0, "OK")
    assert (rc_unsafe_w, rc_bad_w, mcp._resolve_worker_gov_ctx(repo1.parent / "no_gov", repo1.parent / "no_gov" / "scripts")) == (1, 1, None)


def test_g2_fast_mcp_reparse_seal_and_cloud_mount(
    mcp_signed_repo: Tuple[Any, Path, Path, str], isolated_ex06_root: Path, tmp_path: Path,
) -> None:
    """[C-076][C-082] Verify reparse junction, min TCB diagnose, HMAC seal, and cloud mount checks."""
    from _internal.nk_common import oracle_lock as ol

    mcp, repo1, kp1, _orig_lock = mcp_signed_repo
    ex_kp = isolated_ex06_root / "governance_hmac.key"
    shutil.copy2(kp1, ex_kp)
    junc_t, junc_p = tmp_path / "rep_tgt", tmp_path / "reparse_probe"
    junc_t.mkdir()
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(junc_t), str(junc_p))
    else:
        junc_p.symlink_to(junc_t, target_is_directory=True)
    try:
        rep_chain = mcp._has_reparse_chain(junc_p / "x.py")
    finally:
        if sys.platform == "win32":
            os.rmdir(str(junc_p))
        else:
            junc_p.unlink(missing_ok=True)

    min_r = _make_g2_repo(tmp_path, "mcp_min_tcb")
    for req_rel in mcp._REQUIRED_LOCK_FILES:
        rf = min_r / "scripts" / req_rel
        rf.parent.mkdir(parents=True, exist_ok=True)
        rf.write_text("# req\n", encoding="utf-8")
    min_map = {r: ol.compute_lf_sha256(min_r / "scripts" / r) for r in mcp._REQUIRED_LOCK_FILES}
    min_map["nk_sovereign_mcp.py"] = "0" * 64
    ol.write_oracle_lock_manifest(min_r / "nk_tracking" / "governance_lock.json", min_r / "scripts", min_map, sign_hmac=True, hmac_key_path=ex_kp)
    min_diag_rc, min_diag = mcp._diagnose_gov_lock(min_r, min_r / "scripts")
    with pytest.raises(RuntimeError):
        mcp._verify_gov_lock_seal_stdlib(repo1, b"{}", {"files": {}, "hmac_sha256": "bad"}, require_hmac=True)
    assert rep_chain is True
    assert (mcp._bytes_match_sha_eol((repo1 / "scripts" / "nk_sovereign_mcp.py").read_bytes(), "short"), mcp._verify_gov_lock_seal_stdlib(repo1, b"{}", {}, require_hmac=False)) == (False, None)
    assert (min_diag_rc, bool(min_diag["mismatches"]), mcp._is_cloud_mount_stdlib(Path("G:/Il mio Drive/x")), mcp._is_cloud_mount_stdlib(repo1)) == (1, True, True, False)


def test_g2_fast_mcp_batch_verify_and_rpc_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076][C-082] Verify run_batch_verify RSI/mutation gates, DAST claim validation, and RPC dispatch loop."""
    from _internal import nk_sovereign_mcp as gpo
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he, rpc_transport as hs, token_broker as tb

    repo = _make_g2_repo(tmp_path, "hs_batch")
    (repo / ".staging" / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    sig_rep, vac_mut, dast_raw = tmp_path / "sig.json", tmp_path / "vac.json", tmp_path / "dast.json"
    sig_rep.write_text(json.dumps({"report_signature": {"hmac_sha256": "a" * 64}}), encoding="utf-8")
    vac_mut.write_text(json.dumps({"status": "PASS", "mutants_total": 0}), encoding="utf-8")
    dast_raw.write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")

    to_flag = [False]

    def _fake_cmd(cmd: List[str], *_a: Any, **_kw: Any) -> Dict[str, Any]:
        if to_flag[0]:
            return {"exit_code": 1, "timed_out": True, "stdout": "", "stderr": "to", "parsed_json": None}
        if "--out-report" in cmd:
            Path(cmd[cmd.index("--out-report") + 1]).write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "stdout": "{}", "stderr": "", "parsed_json": {"passed": True, "verdict": "PASS", "mutants_total": 1}}

    monkeypatch.setattr(gpo, "run_sandboxed_cmd", _fake_cmd)
    bv_ok = gpo.run_batch_verify({"lane_id": "la_bv", "with_mutation": True, "with_coverage": True, "strict_verify": True}, repo, "la_bv", "cid_bv")
    to_flag[0] = True
    bv_to = gpo.run_batch_verify({"with_coverage": False, "with_mutation": False, "timeout": 15}, repo, "", "cid_bv")
    for bad_to in (True, "abc", 0, -5, float("nan")):
        with pytest.raises(ValueError):
            gpo._parse_batch_timeout({"timeout_sec": bad_to})

    monkeypatch.setattr(tb, "TokenBroker", SimpleNamespace(evaluate_and_promote=lambda *a, **kw: {"status": "OK", "reason": "ok", "tier": "TIER_A"}))
    rc_bw = hs.run_broker_worker_dispatch(in_stream=io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "c_wrk"})), out_stream=io.StringIO())
    loop_out = io.BytesIO()
    hs._dispatch_rpc_loop(repo, hc, he, in_stream=SimpleNamespace(buffer=io.BytesIO(b'[1, 2]\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n')), out_stream=SimpleNamespace(buffer=loop_out))
    loop_txt = loop_out.getvalue().decode("utf-8")
    req_list = hs._handle_rpc_request({"id": 1, "method": "tools/list"}, repo, hc, he)
    err_disp = hs._dispatch_rpc_tools_call(5, {"name": "boom"}, repo, SimpleNamespace(dispatch_tool_call=lambda *_a: (_ for _ in ()).throw(RuntimeError("x"))), he)
    assert (bv_ok["status"], bv_to["status"]) == ("OK", "ERROR")
    assert (gpo._is_vacuous_mut_pass(vac_mut), gpo._has_hmac_sig(sig_rep)) == (True, True)
    assert (gpo._resolve_eff_mut_ok(True, True, vac_mut), gpo._effective_sast_ok(True, sig_rep, True)) == (False, True)
    assert gpo._eval_probe_ok(0, {}, {"verdict": "PASS"}, dast_raw, True) is True
    assert (rc_bw, len(req_list["result"]["tools"]) >= 9, err_disp["result"]["isError"]) == (0, True, True)
    assert ("-32600" in loop_txt, '"id": 7' in loop_txt) == (True, True)


def test_g2_fast_mcp_batch_checks_rsi_and_rpc_args(tmp_path: Path) -> None:
    """[C-076][C-082] Copre helper batch_verify RSI, rpc_transport args, gov_lock headers e token_broker."""
    from _internal import nk_sovereign_mcp as gpo
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he, rpc_transport as hs, token_broker as tb

    bad_gov = tmp_path / "bad_gov_ex.json"
    bad_gov.write_text("{bad", encoding="utf-8")
    gov_c = hc._check_single_gov_lock_header(bad_gov)
    bad_gov.write_text(json.dumps({"files": {}, "combined_sha256": "bad"}), encoding="utf-8")
    assert list(map(lambda d: bool(gpo._check_rsi_conflict_and_penalty(d)), ({"epistemic_conflict": True}, {"gaming_penalty": 1}))) == [True, True]
    for flag in (
        bool(gpo._check_rsi_certification_fields({"certification_tier": "CERTIFIED_PASS", "status": "FAIL"}, True)),
        bool(gpo._check_rsi_scores({"g_hard": 0, "q_v2": 100.0})),
        len(hs._cmd_ast_guard({"targets": ["scripts/a.py"], "allowed_files": ["scripts/a.py"]}, tmp_path, "la_1")) > 2,
        hs._validate_pytest_args("--badflag") is not None,
        he._validate_dast_claims({"status": "FAIL", "passed": True}) is not None,
    ):
        assert flag is True
    assert (gpo._check_cert_tier_value("STATIC_PASS", False), hs._parse_clean_allowed_files("a.py, b.py"), he._normalize_status_and_tier("REQUIRES_HUMAN_TIER_C", "TIER_A")) == (None, "a.py,b.py", ("BLOCKED", "TIER_A"))
    assert (gov_c.startswith("governance_lock_corrupt:"), hc._check_single_gov_lock_header(bad_gov)) == (True, "governance_lock_invalid_schema")
    assert hc._handle_session_grant_control({"action": "issue"}, tmp_path, "cid_hs1")["reason"] == "grant_issue_forbidden_in_mcp"
    for tier, exp in (("TIER_A", (False, 0, "OK", "ok")), ("TIER_B", (True, 1, "ERROR", "tier_quota_consume_failed"))):
        assert tb._resolve_finalize_outcome(tier, 0, "", False, False) == exp
    assert tb._check_ext_auto_grant_allowed(tmp_path, {"allowed_tier": "TIER_B_AUTO_EXT"}, "TIER_B") == "tier_b_auto_ext_denied_on_hub"
    assert (tb._norm_rel_scope_str("./a//b/"), tb._scope_covers_all_paths(["scripts/"], ["scripts/a.py"]), tb._parse_broker_stdout("bad")) == (("a/b/", True), None, {})


def test_g2_fast_mcp_git_push_ops_and_handlers_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076][C-082] Verify nk_git_push safety/circuit-breaker, MCP dispatch_tool_call handlers, and queue FSM."""
    from _internal import nk_sovereign_mcp as gpo
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he, rpc_transport as hs

    repo = _make_g2_repo(tmp_path, "hs_repo")
    monkeypatch.setattr(he, "run_sandboxed_cmd", lambda *_a, **_k: {"exit_code": 1, "parsed_json": None, "stderr": "worker crash", "stdout": ""})
    monkeypatch.setattr(hc, "run_sandboxed_cmd", lambda *_a, **_kw: {"exit_code": 0, "timed_out": False, "stdout": '{"ok":1}', "stderr": "", "parsed_json": {"ok": 1}})
    h12, key_b, led_p = gpo.repo_path_hash12(repo.resolve()), b"k" * 32, tmp_path / "led.json"
    push_ok = all(map(lambda _: gpo._reserve_push_ledger_slot(h12, led_p, key_b, {"ts": time.time(), "conv_id": "c1"}) is None, (0, 1, 2)))
    cb_err = gpo._check_push_circuit_breaker(h12, led_p, key_b)
    sgs.issue_session_grant(repo, "cid_gpo", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=2)
    prot_den = gpo.execute_nk_git_push({"branch": "main", "force": True}, repo, "cid_gpo")["reason"]
    inv_br = list(map(lambda b: gpo.execute_nk_git_push({"branch": b}, repo, "cid_gpo")["reason"], ("refs/heads/main", "a//b", "feat.lock")))

    sgs.issue_session_grant(repo, "cid_hc", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=3)
    sgs.issue_session_grant(repo, "cid_q", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=3)
    calls = list(map(lambda item: hc.dispatch_tool_call(item[0], item[1], repo)["status"], (("unknown_tool", {}), ("nk_preflight_status", {"repo_root": "../esc"}), ("nk_preflight_status", {"action": "status"}), ("nk_lane_ops", {"action": "list"}), ("nk_lane_ops", {"action": "register", "conv_id": "cid_hc", "lane_id": "l1", "force": True}), ("nk_verify_nvme", {"action": "ast_guard", "conv_id": "cid_hc"}), ("nk_verify_nvme", {"action": "bogus"}), ("nk_tensor_rsi_step", {"step": "propose", "conv_id": "cid_hc", "input": {"approved_reduction": True}}), ("nk_session_grant_control", {"action": "revoke", "conv_id": "cid_hc"}), ("nk_staging_and_scribe", {"action": "dry_run_promote", "conv_id": "cid_hc"}), ("nk_git_push", {"conv_id": "bad!"}))))
    q_seq = list(map(lambda act: hc.dispatch_tool_call("nk_queue_and_handoff", {"action": act, "conv_id": "cid_q", "pending_lanes": ["lq1", "lq2"], "lane_id": "lq1"}, repo)["status"], ("queue_init", "queue_advance", "queue_pause_compact", "queue_resume_compact", "queue_pause")))
    (repo / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"files": {"missing.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    lock_den = gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_gpo")["reason"]
    assert gpo._validate_push_auth(repo, "default_1")["reason"] == "missing_or_invalid_conv_id"
    assert gpo._validate_remote_and_branch({"remote": "-bad", "branch": "main"}, repo, {})[2] == "GIT_PUSH_INVALID_REMOTE"
    assert gpo._build_git_push_flags({"dry_run": True, "set_upstream": True, "push_tags": True}, True) == ["--dry-run", "--set-upstream", "--force-with-lease", "--tags"]
    assert (cb_err, prot_den) == ("GIT_PUSH_CIRCUIT_BREAKER_TRIPPED", "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED")
    assert list(map(gpo._is_force_protected_branch, ("refs/heads/main", "refs/heads/release/v1", "feat/ok"))) == [True, True, False]
    assert (inv_br == ["GIT_PUSH_INVALID_OR_DETACHED_BRANCH"] * 3, lock_den, push_ok) == (True, "GIT_PUSH_LOCK_DRIFT_DENIED", True)
    assert (bool(hs._resolve_confined_repo_root({"repo_root": "../esc"}, repo)[1]), hs._validate_verify_args("ast_guard", {"targets": ["-bad"]}) is not None) == (True, True)
    assert (he.run_token_broker_worker(repo, conv_id="cid_hs1")["status"], he.adapt_broker_receipt(repo, {"status": "TIER_REDLINE_BLOCKED", "reason": "red"}, conv_id="cid_hc")["tier"]) == ("ERROR", "TIER_REDLINE")
    assert (calls == ["DENIED", "DENIED", "OK", "OK", "DENIED", "OK", "DENIED", "OK", "OK", "OK", "DENIED"], q_seq == ["OK"] * 5) == (True, True)


def test_g2_fast_mcp_token_broker_promote_and_job_exec(
    mcp_broker_ws: Tuple[Path, Path, str, Dict[str, Any], Dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-076][C-082] Verify TokenBroker promotion, Tier A/C/TOCTOU guards, win32 job exec, and git_push dry_run."""
    from _internal import nk_sovereign_mcp as gpo
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_exec as he, token_broker as tb

    b_repo, kp, man_sha, dast_rep, rsi_rep = mcp_broker_ws
    monkeypatch.setattr(tb, "exec_in_win32_job", lambda *_a, **_k: (0, False, '{"status":"PROMOTED"}', ""))
    res_b = tb.TokenBroker.evaluate_and_promote(b_repo, "cid_tb", lane_id="la_tb", dast_report=dast_rep, rsi_report=rsi_rep, dry_run=False, git_sync=True, verify_baseline=True, keep_staging=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)

    stg_d = tmp_path / "toctou_stg"
    stg_d.mkdir()
    (stg_d / "a.txt").write_text("hi", encoding="utf-8")
    t_mis = tb._verify_staging_toctou_locked(tmp_path, "c", "l", "TIER_A", {"stg_dir": stg_d, "stg_sha": "0" * 64, "excl_lanes": False}, None)
    red_r, a_r, e_r = _make_g2_repo(tmp_path, "tb_red"), _make_g2_repo(tmp_path, "tb_a"), _make_g2_repo(tmp_path, "tb_e")
    (red_r / ".staging" / "nk_tracking").mkdir(parents=True)
    (red_r / ".staging" / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
    (a_r / ".staging" / "docs").mkdir(parents=True)
    (a_r / ".staging" / "docs" / "n.md").write_text("# hi\n", encoding="utf-8")
    monkeypatch.setattr(he, "_spawn_in_job", lambda *_a, **_k: SimpleNamespace(pid=42, returncode=0, stdin=None, stdout=None, stderr=None, kill=lambda: None, wait=lambda timeout=None: 0, communicate=lambda **_k: ('{"ok": 1}\n', "")))
    rc_w32, to_w32, out_w32, _ = he.exec_in_win32_job([sys.executable, "-c", "print(repr({'ok': 1}).replace(chr(39), chr(34)))"], str(b_repo), he.build_clean_env(b_repo), 0, 5.0)
    with pytest.raises(OSError):
        he._abort_unassigned_proc(SimpleNamespace(kill=lambda: None, wait=lambda timeout=None: None, stdin=None, stdout=None, stderr=None), "abort_test")

    sgs.issue_session_grant(b_repo, "cid_po", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=2, key_path=kp)
    push_res = gpo.execute_nk_git_push({"branch": "feat/ok", "dry_run": True}, b_repo, "cid_po", verify_locks_fn=lambda *_a, **_k: {"passed": True}, run_sub_fn=lambda *_a, **_k: (0, False, "pushed", ""))
    assert (res_b["status"], res_b.get("reason"), res_b["details"].get("quota_burned")) == ("OK", "ok", True)
    assert tb.TokenBroker.evaluate_and_promote(red_r, "cid_tb", dry_run=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)["status"] == "BLOCKED"
    assert tb.TokenBroker.evaluate_and_promote(a_r, "cid_tb", dry_run=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)["reason"] == "dry_run_6_proofs_passed"
    assert tb.TokenBroker.evaluate_and_promote(e_r, "cid_tb", dry_run=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)["reason"] == "empty_staging"
    assert t_mis["reason"] == "staging_toctou_mismatch" and push_res["status"] == "OK"
    assert (rc_w32, to_w32, he._parse_stdout_json(out_w32)) == (0, False, {"ok": 1})
    assert "...[TRUNCATED]" in he._bound_text("x" * 66000) and he._load_and_verify_signed_report(b_repo, man_sha, tmp_path / "miss.json", "dast", kp)[1] is not None


def test_g2_fast_transcript_tools_cli_and_grounding(
    transcript_mod_ws: Tuple[Path, Path, Path, Path, Path, Path, Path],
) -> None:
    """[C-076][C-083] Verify nk_transcript_tools CLI dispatch and report grounding."""
    from _internal import nk_transcript_tools as ee
    from _internal.nk_transcript_tools import oracle_and_grounding as og
    import nk_transcript_tools as ntt_fac

    gr_r, man_p, rep_ok, rep_bad, brain_d, _many_b, _tp_main = transcript_mod_ws
    cli_rcs = [ee.main(argv) for argv in (["locate", "--conversation-id", "main_cid", "--brain-dir", str(brain_d)], ["compliance", "--conversation-id", "main_cid", "--brain-dir", str(brain_d)], ["compliance", "--conversation-id", "no_cid", "--brain-dir", str(brain_d)], ["evidence", "--conversation-id", "no_cid", "--brain-dir", str(brain_d), "--message", "ok"], ["oracle-lock", "verify", "--root", str(gr_r), "--lock-file", "nk_tracking/oracle_lock.json"], ["report-conflict", "--root", str(gr_r), "--test-a", "a", "--test-b", "b"], ["lint-ears", "--text", "1. QUANDO x, IL SISTEMA DEVE y."], ["verify-grounding", "--report", str(rep_ok), "--manifest", str(man_p)], ["lint-ste100", "--text", "Frase corta.", "--strict"], ["lint-prompt", "--text", "procedi"])]
    assert (cli_rcs == [0, 1, 2, 0, 0, 0, 0, 0, 0, 0], ntt_fac.main(["lint-prompt", "--text", "procedi"])) == (True, 0)
    assert og.verify_report_grounding(gr_r / "no_rep.md")["status"] == "MISSING_REPORT"
    assert (og.verify_report_grounding(rep_ok, manifest_path=man_p, lane_id="lane_gr")["passed"], og.verify_report_grounding(rep_bad, lane_id="lane_gr")["passed"]) == (True, False)
    assert (not og._is_explicitly_negated_script_mention("python scripts/fake.py", 7, 22, "fake.py"), og._is_explicitly_negated_script_mention("modulo rimosso fake.py", 15, 22, "fake.py")) == (True, True)


def test_g2_fast_transcript_tools_locate_compliance_and_ste100(
    transcript_mod_ws: Tuple[Path, Path, Path, Path, Path, Path, Path],
) -> None:
    """[C-076][C-083] Verify nk_transcript_tools locate, hydration, compliance, STE-100, and oracle locks."""
    from _internal.nk_transcript_tools import locate_and_compliance as lc, oracle_and_grounding as og

    gr_r, _man_p, _rep_ok, _rep_bad, brain_d, many_b, tp_main = transcript_mod_ws
    recs_after = lc.load_transcript_records(tp_main, only_after_last_turn=True, hydrate_truncated=True)
    comp_res = lc.analyze_compliance(tp_main)
    ste_res = og.verify_ste100_compliance("---\ntitle: x\n---\n```py\nignored\n```\nFrase buona.\nTesto \u2014 inciso sbagliato con " + " ".join(["parola"] * 35) + ".\n")
    conf_p, _ = og.handle_report_conflict(gr_r, "t1", "t2", lane_id="lane_c1")
    ol_res, ol_rc = og.handle_oracle_lock("create", gr_r / "tests", gr_r / "nk_tracking" / "oracle_lock.json")
    _, ol_vrc = og.handle_oracle_lock("verify", gr_r / "tests", gr_r / "nk_tracking" / "oracle_lock.json")
    assert (lc.discover_active_main_transcript(brain_d, max_age_seconds=3600.0), lc.discover_active_main_transcript(many_b, max_age_seconds=3600.0)) == (tp_main, many_b / "d_0" / ".system_generated" / "logs" / "transcript.jsonl")
    assert (lc.count_transcript_steps(tp_main)[0] >= 4, len(recs_after), recs_after[0].get("content")) == (True, 4, "line hydrated")
    assert (comp_res["blind_read_errors"] >= 1, comp_res["external_writes_outside_staging"] >= 1, lc.locate_transcript(conversation_id="main_cid", brain_dir=brain_d)[1], lc.locate_transcript(None, None, brain_d)[1]) == (True, True, 0, 2)
    assert (not ste_res["passed"], ste_res["violations_count"] >= 2, conf_p["lane_id"], ol_rc, ol_res["passed"], ol_vrc) == (True, True, "lane_c1", 0, True, 0)


def test_g2_fast_transcript_evidence_hmac_and_fsm(tmp_path: Path) -> None:
    """[C-076][C-083] Verify nk_transcript_tools HMAC MCP receipts and multi-step FSM."""
    from _internal import nk_transcript_tools as ee
    from _internal.nk_common import command_ledger as cl

    repo = _make_g2_repo(tmp_path, "repo_ev")
    rec_ok = cl.sign_report_payload("mcp", {"tool_name": "nk_promote_and_refreeze", "status": "OK", "exit_code": 0, "passed": True, "details": {"ast_guard_validator": "ok", "win32_2pc_engine": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
    tp = tmp_path / "tp_mcp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "Run promotion"}, {"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}, {"type": "TOOL_RESULT", "toolCallId": "tc1", "output": json.dumps(rec_ok)})
    ev_ok, code_ok = ee.check_evidence(tp, "CONVERGED_OPTIMAL verified exit_code: 0", repo_root=repo)
    tp.write_text("", encoding="utf-8")
    _append_jsonl(tp, {"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc2", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}, {"type": "TOOL_RESULT", "toolCallId": "tc2", "output": json.dumps(dict(rec_ok, exit_code=1))})
    ev_bad, code_bad = ee.check_evidence(tp, "CONVERGED_OPTIMAL", repo_root=repo)

    rec_fsm = cl.sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "details": {"action": "ast_guard"}}, repo)
    tp_fsm = tmp_path / "tp_fsm.jsonl"
    _append_jsonl(tp_fsm, {"type": "USER_INPUT", "content": "Run checks"}, {"type": "MODEL", "tool_calls": [{"name": "run_command", "id": "c1", "arguments": {"CommandLine": "python scripts/ast_guard_validator.py --json"}}]}, {"type": "TOOL_RESULT", "toolCallId": "c1", "output": "Command exited with code 1."}, {"type": "MODEL", "tool_calls": [{"name": "run_command", "id": "c2", "arguments": {"CommandLine": "python scripts/ast_guard_validator.py --json"}}]}, {"type": "TOOL_RESULT", "toolCallId": "c2", "output": "Command exited with code 0."}, {"type": "MODEL", "tool_calls": [{"name": "call_mcp_tool", "id": "c3", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]}, {"type": "TOOL_RESULT", "toolCallId": "c3", "output": json.dumps({"content": [{"type": "text", "text": json.dumps(rec_fsm)}]})})
    ev_pass, rc_pass = ee.check_evidence(tp_fsm, "100% PASSED exit_code: 0", repo_root=repo)
    ev_cf, rc_cf = ee.check_evidence(None, "100% PASSED", repo_root=repo)
    assert (code_ok, ev_ok["verified_exit_zero"], ev_ok["passed"], code_bad, ev_bad["verified_exit_zero"]) == (0, True, True, 1, False)
    assert (rc_pass, ev_pass["verified_exit_zero"], ev_pass["target_states"]["ast_guard_validator"]["runs"]) == (0, True, 3)
    assert (rc_cf, ev_cf["passed"], ee._classify_mcp_targets(None, "custom", {})) == (1, False, ["custom"])


def test_g2_fast_transcript_anti_spoofing_and_ears(tmp_path: Path) -> None:
    """[C-076][C-083] Verify nk_transcript_tools MCP anti-spoofing, unstage write, and EARS lint."""
    from _internal import nk_transcript_tools as ee
    from _internal.nk_common import command_ledger as cl
    from _internal.nk_transcript_tools import locate_and_compliance as lc, oracle_and_grounding as og

    repo = _make_g2_repo(tmp_path, "repo_ev2")
    rec_pref = cl.sign_report_payload("mcp", {"tool_name": "nk_preflight_status", "status": "OK", "exit_code": 0, "details": {"ast_guard_validator": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
    tp_sp = tmp_path / "tp_sp.jsonl"
    _append_jsonl(tp_sp, {"type": "USER_INPUT", "content": "Verify"}, {"source": "MODEL", "tool_calls": [{"toolName": "call_mcp_tool", "toolCallId": "c1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]}, {"type": "TOOL_RESULT", "toolCallId": "c1", "output": json.dumps(rec_pref)})
    ev_sp, rc_sp = ee.check_evidence(tp_sp, "100% PASSED exit_code: 0", repo_root=repo)
    fail_res = ee._evaluate_sovereign_mcp_event({"output_text": json.dumps(cl.sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "ERROR", "exit_code": 2}, repo)), "corr_tool": "call_mcp_tool", "corr_args": {"ServerName": "nk-sovereign-mcp"}}, repo, None)
    assert (rc_sp, ev_sp["verified_exit_zero"], fail_res[0], fail_res[2]) == (1, False, True, 2)
    assert (ee._is_sovereign_mcp_event("mcp_nk-sovereign-mcp_nk_verify_nvme", {}), ee._is_sovereign_mcp_event("call_mcp_tool", {"ToolName": "nk_verify_nvme"})) == (True, False)
    assert (ee._extract_mcp_receipt_json("noise {bad} " + json.dumps({"content": [{"text": json.dumps(rec_pref)}]})), ee._evaluate_sovereign_mcp_event({"corr_tool": "call_mcp_tool", "corr_args": {}, "output_text": "no json"}, repo, None)) == (rec_pref, (True, ["call_mcp_tool"], 1))
    assert (ee.is_read_file_output("x", "read_file"), ee.extract_command_exit_code("Command exited with code 0.", "run_command"), ee.extract_command_exit_code("Command exited with code 0.", "read_file")) == (True, 0, None)
    assert (not ee.lint_ears_requirements("1. QUANDO x, IL SISTEMA DEVE ok.\n2. Rotto.")["passed"], lc._is_unstage_external_cmd_write("Set-Content 'NK Proget/Online/x.py' a"), not lc._is_unstage_external_cmd_write("cat 'NK Proget/Online/x.py'"), og.clean_tool_str("'abc'")) == (True, True, True, "abc")


def _probe_win32_stdin_di(pis: Any, monkeypatch: pytest.MonkeyPatch, fd: int) -> Tuple[bool, bool]:
    with monkeypatch.context() as mp:
        if sys.platform != "win32":
            last_e = [0]
            fk_ct = SimpleNamespace(set_last_error=lambda v: last_e.__setitem__(0, v), get_last_error=lambda: last_e[0], c_void_p=lambda x: x, c_uint32=lambda x=0: SimpleNamespace(value=x), byref=lambda x: x)
            mp.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=lambda h: h))
            mp.setattr(pis, "_fg_attr", lambda n, fb=None: (lambda: (fk_ct, None)) if n == "_get_k32" else fb)
            bad_ft = pis._win32_stdin_ready(fd, k32=SimpleNamespace(GetFileType=lambda _h: fk_ct.set_last_error(5) or 0, PeekNamedPipe=lambda *_a: 0))
        else:
            bad_ft = pis._win32_stdin_ready(fd, k32=SimpleNamespace(GetFileType=lambda _h: ctypes.set_last_error(5) or 0, PeekNamedPipe=lambda *_a: 0))
        pipe_fail = pis._win32_stdin_ready(fd, k32=SimpleNamespace(GetFileType=lambda _h: pis._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 0))
    return bad_ft, pipe_fail


def _probe_win32_stdin_mutants(pis: Any, monkeypatch: pytest.MonkeyPatch) -> List[str]:
    peek_calls, sleeps = [0], []
    fk_ct = SimpleNamespace(
        set_last_error=lambda _v: None, get_last_error=lambda: 0,
        c_void_p=lambda h: h, c_uint32=lambda v=0: SimpleNamespace(value=v), byref=lambda x: x,
    )
    fk_poll = SimpleNamespace(PeekNamedPipe=lambda *_a: peek_calls.__setitem__(0, peek_calls[0] + 1) or 1)
    fk_pipe_fail = SimpleNamespace(GetFileType=lambda _h: pis._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 0)
    with monkeypatch.context() as mp:
        mp.setattr(pis.time, "sleep", sleeps.append)
        poll_empty = pis._poll_win32_pipe_ready(fk_poll, fk_ct, 1)
        mp.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=lambda _fd: 123))
        mp.setattr(pis.sys, "platform", "linux")
        mp.setattr(pis, "_fg_attr", lambda n, fb=None: (lambda: (fk_ct, None)) if n == "_get_k32" else fb)
        lin_with_k32 = pis._win32_stdin_ready(0, k32=fk_pipe_fail)
        mp.setattr(pis.sys, "platform", "win32")
        mp.setattr(pis, "_fg_attr", lambda n, fb=None: (lambda: (None, fk_pipe_fail)) if n == "_get_k32" else fb)
        none_ctypes_ok = pis._win32_stdin_ready(0)
    got = (poll_empty, peek_calls[0], len(sleeps), lin_with_k32, none_ctypes_ok)
    return [] if got == (False, 6, 5, False, True) else [f"stdin_mut:{got!r}"]


def test_g2_fast_acs_state_win32_stdin_and_pipes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_state Win32 stdin/pipe and reparse guards."""
    from _internal.nk_hook_gate import constants as hg_c, pre_invocation_state as pis

    d = tmp_path / "safe_d"
    d.mkdir()
    f = d / "ok.json"
    f.write_text("{}", encoding="utf-8")
    f_r3 = tmp_path / "r3_c.txt"
    f_r3.write_text("x", encoding="utf-8")
    with open(f_r3, "r", encoding="utf-8") as fh:
        fd = fh.fileno()
        bad_ft, pipe_fail = _probe_win32_stdin_di(pis, monkeypatch, fd)
        reg_ok, fifo_res = pis._win32_stdin_ready(fd), pis._posix_fifo_ready(fd)

    def _tty_true() -> bool:
        return True

    def _tty_false() -> bool:
        return False

    stdin_reads = list(map(lambda st: pis._read_stdin_safe(stdin_stream=st), (SimpleNamespace(isatty=_tty_true), io.StringIO('{"k": 1}'), SimpleNamespace(isatty=_tty_false, read=_boom_os))))
    can_reads = list(map(lambda st: pis._can_read_stdin_stream(stdin_stream=st), (SimpleNamespace(isatty=_tty_true), SimpleNamespace(isatty=_tty_false, fileno=_boom_os))))
    r_fd, w_fd = os.pipe()
    try:
        os.write(w_fd, b"x")
        pipe_ok = (pis._win32_stdin_ready, pis._posix_fifo_ready)[sys.platform != "win32"](r_fd)
    finally:
        os.close(r_fd)
        os.close(w_fd)
    with monkeypatch.context() as mp:
        mp.setattr(pis.sys, "platform", "linux")
        non_win_ok = pis._win32_stdin_ready(0)
    res_pipes = [reg_ok, bad_ft, pipe_fail, pipe_ok, non_win_ok]
    assert (pis._safe_int_val(42, 10, min_val=5), pis._safe_int_val("42", 10, min_val=5), pis._safe_int_val(True, 10, min_val=1)) == (42, 10, 10)
    assert (pis._is_reparse_or_symlink(d), pis._is_safe_dir(str(d)), pis._is_safe_dir(str(tmp_path / "miss"))) == (False, True, False)
    assert (pis._stat_safe_file(str(f)) is not None, bool(pis._is_safe_file(str(f))), pis._is_safe_file(str(d)), pis._fg_attr("_missing_xyz", "fb")) == (True, True, None, "fb")
    assert res_pipes == [True, False, False, True, True]
    assert (stdin_reads == ["", '{"k": 1}', ""], can_reads == [False, True], "nk_hooks" not in hg_c._SAFE_DIR_COMPONENTS, fifo_res) == (True, True, True, True)


def test_g2_fast_acs_thresholds_overlay_merge(
    acs_state_mod_ws: Tuple[Path, Path, Path, Path, Path, Path],
) -> None:
    """[C-026][C-028][C-083] Verify ACS threshold loading, profile merge, and staging overlay."""
    from _internal.nk_hook_gate import pre_invocation_anchors as pia

    bad_cfg, ws_ov, *_ = acs_state_mod_ws
    bad_doc = pia._load_parsed_thresholds_doc([str(bad_cfg)])
    (bad_cfg / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 90_000, "cooldown_s": 12.5}}), encoding="utf-8")
    res_th = pia._load_acs_thresholds([str(bad_cfg)], profile="unknown")
    merged_th = pia._merge_profile_acs({"autonomous_context_shield": {"z1_tokens": 100}, "profiles": {"custom": {"autonomous_context_shield": {"z1_tokens": 200}}}}, "custom")
    assert (bad_doc, pia._merge_profile_acs({}, "generation"), merged_th) == (None, None, {"z1_tokens": 200})
    assert (res_th["z1_tokens"], res_th["cooldown_s"], res_th["fallback_steps"]["z1"]) == (90_000, 12.5, 150)
    assert pia._load_parsed_thresholds_doc([str(ws_ov)])["autonomous_context_shield"]["z1_tokens"] == 100
    assert pia._load_parsed_thresholds_doc([str(ws_ov)], allow_staging_overlay=True)["autonomous_context_shield"]["z1_tokens"] == 999


def test_g2_fast_acs_roots_and_reparse_junc(
    acs_state_mod_ws: Tuple[Path, Path, Path, Path, Path, Path], acs_junc_dir: Path,
) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_state root resolution, conv_id, and reparse guards."""
    from _internal.nk_hook_gate import pre_invocation_state as pis

    _, _, ws_srw, hub_srw, ext_srw, tp_srw = acs_state_mod_ws
    hdir = pis._get_hooks_temp_dir() or ""
    assert (Path(pis._resolve_eff_root({"workspacePaths": [str(ws_srw)]}, None)), Path(pis._resolve_hub_and_project_roots({}, str(hub_srw))[0]), pis._resolve_hub_and_project_roots({}, str(ext_srw))[1]) == (hub_srw.resolve(), hub_srw.resolve(), str(ext_srw.resolve()))
    assert (pis._resolve_explicit_conv_id(None, {}), pis._resolve_conv_id(None, {}, str(hub_srw)).startswith("default_"), len(pis._candidate_roots(str(hub_srw / ".staging")))) == (None, True, 2)
    assert (pis._resolve_transcript_path(str(tp_srw), {}, None), pis._is_valid_conv_id("x" * 65), pis._is_valid_conv_id("bad/id"), pis._is_valid_conv_id("ok_id-1")) == (str(tp_srw), False, False, True)
    assert (hdir.lower().endswith("nk_hooks"), pis._is_reparse_or_symlink(acs_junc_dir), pis._is_safe_dir(str(acs_junc_dir)), pis._stat_safe_file(str(acs_junc_dir))) == (True, True, False, None)
    assert pis._open_mutex_with_fallback(lambda _n, wait_ms=0: (None, False, "access denied"), "cid_fb")[0] is None


def _probe_fastguard_mutex_pair(pis: Any, monkeypatch: pytest.MonkeyPatch) -> Tuple[Any, int, Any]:
    with monkeypatch.context() as mp:
        if sys.platform != "win32":
            from _internal.nk_common import nvme_storage_guards as nsg
            mp.setattr(pis.sys, "platform", "win32")
            mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_kw: (101, True, None))
            mp.setattr(nsg, "release_win32_mutex", lambda *_a, **_kw: None)
        h1, l1, h2 = pis._acquire_fastguard_mutex("cid_m1"), len(sys.path), pis._acquire_fastguard_mutex("cid_m1")
        pis._release_fastguard_mutex(h2)
        pis._release_fastguard_mutex(h1)
    return h1, l1, h2


def test_g2_fast_acs_rmw_state_and_mutex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_state atomic RMW state and FastGuard mutex."""
    from _internal.nk_hook_gate import pre_invocation_state as pis

    st = pis._default_state()
    st["steps"] = 10
    pis._reset_state_on_compaction(st, 512, new_epoch=2)
    hdir = pis._get_hooks_temp_dir() or ""
    sp_bad, sp_ok, dir_t = Path(hdir) / "bad_s.json", Path(hdir) / "ok_s.json", tmp_path / "dir_t"
    sp_bad.write_text("{corrupt", encoding="utf-8")
    dir_t.mkdir()
    loaded_bad, ex_b, rec_b = pis._load_state_with_exists(str(sp_bad))
    monkeypatch.setattr(pis.time, "sleep", lambda _s: None)
    ok_d, err_d = pis._save_state_atomic(str(dir_t), st)
    pis._save_state_atomic(str(sp_ok), st)

    ws_mtx = tmp_path / "ws_mtx"
    orig_names, orig_refs, orig_path = list(pis._FACADE_MOD_NAMES), list(pis._FACADE_MOD_REFS), list(sys.path)
    fg_map = {"_SCRIPT_DIR": "", "_WORKSPACE_ROOT": str(ws_mtx)}
    monkeypatch.setattr(pis, "_fg_attr", lambda k, d=None: fg_map.get(k, d))
    try:
        pis._FACADE_MOD_NAMES.clear()
        pis._FACADE_MOD_REFS.clear()
        pis.register_facade_module("")
        pis.register_facade_module("json")
        fac_names = list(pis._FACADE_MOD_NAMES)
        h1, l1, h2 = _probe_fastguard_mutex_pair(pis, monkeypatch)
        mtx_chk = (type(h1) is int, h1 > 0, type(h2) is int, h2 > 0, os.path.join(str(ws_mtx), "scripts") in sys.path, "" not in sys.path, len(sys.path) == l1)
    finally:
        pis._FACADE_MOD_NAMES[:] = orig_names
        pis._FACADE_MOD_REFS[:] = orig_refs
        sys.path[:] = orig_path
    assert (st["compaction_epoch"], st["checkpoint_byte_offset"], st["steps"], st["z2_pre_epoch"]) == (2, 512, 0, -1)
    assert (ex_b, rec_b, loaded_bad["version"], ok_d, err_d is not None) == (True, True, 1, False, True)
    assert (pis._save_state_atomic(None, st), pis._load_state_with_exists(str(sp_ok))[1:]) == ((False, "missing_state_path"), (True, False))
    assert (fac_names, all(mtx_chk)) == (["json"], True)
    assert (pis._load_state_with_exists(str(tmp_path / "absent_st.json"))[1:], pis._resolve_transcript_path(None, {}, "cid_no_host_tp")) == ((False, False), None)


def test_g2_fast_pis_roots_json_and_stdin(tmp_path: Path) -> None:
    """[C-026][C-083] Copre root resolution wrapper/sib, json bytes, stdin stream e candidate roots di pis."""
    from _internal.nk_hook_gate import pre_invocation_state as pis

    d_wrap, d_sib = tmp_path / "pis_nk_wrap", tmp_path / "pis_sib_hub"
    (d_wrap / "NK_Hub" / "scripts").mkdir(parents=True)
    (d_sib / "NK_Hub" / "scripts").mkdir(parents=True)
    (d_sib / "ext" / "app").mkdir(parents=True)
    for raw_b, exp_j in ((b"", None), (b"{bad", None), (b"[1]", None), (b'{"a": 1}', {"a": 1})):
        assert pis._parse_json_bytes(raw_b) == exp_j
    assert (pis._safe_int_val(2, 10, min_val=5), pis._iter_eff_root_candidates({"workspacePaths": [str(tmp_path)]}, None)[4]) == (10, str(tmp_path))
    assert (pis._resolve_eff_root({}, None) is not None, pis._resolve_hub_and_project_roots({}, str(tmp_path))[1]) == (True, str(tmp_path.resolve()))
    assert (pis._resolve_eff_root({}, str(d_wrap)), pis._resolve_hub_and_project_roots({}, str(d_sib / "ext" / "app"))[0]) == (str((d_wrap / "NK_Hub").resolve()), str((d_sib / "NK_Hub").resolve()))
    assert (pis._resolve_explicit_conv_id(None, {"conversationId": "cid_pay_pis"}), pis._load_state(str(tmp_path / "no_state_pis.json"))["version"]) == ("cid_pay_pis", 1)
    assert (pis._persist_state_or_warn(None, {"version": 1}), pis._reset_state_on_truncation({"compaction_epoch": 2, "reanchor_emitted_epoch": 1, "enforced_prompt_sha256": "abc"})) == (None, 0)
    assert (pis._warn_stderr("TAG", "a\nb"), pis._can_read_stdin_stream(stdin_stream=SimpleNamespace(isatty=_boom_os)), pis._can_read_stdin_stream(stdin_stream=SimpleNamespace(isatty=lambda: False))) == (None, True, True)
    assert pis._read_stdin_safe(stdin_stream=None) == ""


def test_g2_fast_pis_state_reparse_and_mutex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026][C-083] Copre reparse DI, load_state recover, mutex fallback/acquire e safe_dir di pis."""
    from _internal.nk_hook_gate import pre_invocation_state as pis

    p_neg = tmp_path / "pis_neg.json"
    p_neg.write_text('{"version":1,"session_start_ns":-1}', encoding="utf-8")
    h_acq = pis._acquire_fastguard_mutex("c_acq_test")
    def _raise_perm(_p: Any) -> Any:
        raise PermissionError("denied")

    with monkeypatch.context() as mp:
        mp.setattr(pis.sys, "platform", "win32")
        mp.setattr(pis.os, "lstat", _raise_perm)
        rep_di = (pis._is_reparse_or_symlink("bad<path>?", k32=SimpleNamespace(GetFileAttributesW=lambda _p: 0x0400)), pis._is_reparse_or_symlink("bad<path>?", k32=SimpleNamespace(GetFileAttributesW=_boom_os)))
    assert (pis._is_reparse_or_symlink(tmp_path / "no_rep_pis"), *rep_di) == (False, True, False)
    assert pis._load_state_with_exists(str(p_neg))[0]["session_start_ns"] > 0
    assert (pis._save_state_atomic(str(tmp_path / "pis_ok_s.json"), {"k": 1}), pis._persist_state_or_warn(str(tmp_path / "no_dir_pis" / "x.json"), {"a": 1})) == ((True, None), None)
    assert pis._open_mutex_with_fallback(lambda n, wait_ms=0: (77, True, "") if "Local" in n else (None, False, "5 access"), "c_fb") == (77, "")
    assert pis._open_mutex_with_fallback(lambda _n, wait_ms=0: (None, False, "other"), "c_fail")[0] is None
    assert (isinstance(pis.is_fastguard_mutex_acquired(), bool), pis._release_fastguard_mutex(h_acq), pis._release_fastguard_mutex(None)) == (True, None, None)
    assert pis._is_subagent_transcript("C:/no_such_tp_pis.jsonl") is False
    assert (pis._stat_safe_file(str(tmp_path / "no_f")), pis._is_safe_file(str(tmp_path / "no_f"))) == (None, None)
    tp_r = pis._resolve_transcript_path(None, {}, "cid_valid_no_tp")
    assert tp_r is None or isinstance(tp_r, str)
    assert _probe_win32_stdin_mutants(pis, monkeypatch) == []


def test_g2_fast_acs_tokens_and_compaction_markers(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation token extraction, compaction markers, and subagent heads."""
    from _internal.nk_hook_gate import pre_invocation as ev

    for rec, exp in (
        ({"usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}, 42000),
        ({"usageMetadata": {"promptTokenCount": 100000, "cachedContentTokenCount": 80000}}, 100000),
        ({"usageMetadata": {"promptTokenCount": 12000}}, 12000),
        ({"usagemetadata": {"promptTokenCount": 500, "cachedContentTokenCount": 100}}, 500),
        ({"usagemetadata": {"promptTokenCount": 1200, "cachedContentTokenCount": 300}}, 1200),
        ({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}}, 1500),
        ({"token_usage": {"context_tokens": 3400}}, 3400),
    ):
        assert ev._extract_tokens(rec) == exp
    for bad_rec in (
        {"usageMetadata": {"promptTokenCount": True}},
        {"usageMetadata": {"promptTokenCount": -1}},
        {"token_usage": {"prompt_tokens": False}},
        {"token_usage": {"input_tokens": -10}},
        {"input_tokens": True, "cache_read_tokens": 10},
        {"input_tokens": 200, "cache_read_tokens": False},
    ):
        assert ev._extract_tokens(bad_rec) is None
    sub_tp, main_tp = tmp_path / "sub.jsonl", tmp_path / "main.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    main_tp.write_text(json.dumps({"source": "USER", "content": "ciao"}) + "\n", encoding="utf-8")
    assert (ev._dict_has_bool_tok({"input_tokens": True}), ev._prepare_token_record({"input_tokens": False}), "usageMetadata" in (ev._prepare_token_record({"usagemetadata": {"promptTokenCount": 50}}) or {})) == (True, None, True)
    assert (ev._has_compaction_marker(b'{"type": "CONTEXT_SUMMARY"}'), ev._has_compaction_marker(b'{"type": "MODEL_RESPONSE"}')) == (True, False)
    assert (ev._is_verified_compaction({"source": "SYSTEM", "type": "CONTEXT_SUMMARY"}), ev._is_verified_compaction({"source": "USER", "compacted": True})) == (True, False)
    assert (ev._is_subagent_transcript(str(sub_tp)), ev._is_subagent_transcript(str(main_tp)), ev.is_subagent_transcript_head.__module__) == (True, False, "_internal.nk_common.transcript_guards")


def test_g2_fast_acs_backscan_and_zone_flags(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation 64KB backscan, compaction offset, velocity, and zone flags."""
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_state as pis

    tp_big, tp_single = tmp_path / "big.jsonl", tmp_path / "single.jsonl"
    tp_big.write_bytes(b'{"source":"SYSTEM","type":"COMPACTION","input_tokens":100}\n' + b'{"source":"MODEL","input_tokens":5000,"pad":"' + (b"x" * 66000) + b'"}\n')
    tp_single.write_bytes(b'{"source":"USER","type":"MSG","note":"CONTEXT_SUMMARY","input_tokens":333,"pad":"' + (b"y" * 66000) + b'"}\n')
    st_bs, st_sp = pis._default_state(), pis._default_state()
    ev._cold_backscan_64kb(str(tp_big), tp_big.stat().st_size, st_bs)
    ev._cold_backscan_64kb(str(tp_single), tp_single.stat().st_size, st_sp)
    st_tr, st_adv, st_vel = {"compaction_epoch": 1, "checkpoint_byte_offset": 100, "epoch_baseline_tokens": 0}, {"compaction_epoch": 2, "checkpoint_byte_offset": 0}, {"last_velocity_delta": 99}
    ev._apply_backscan_compaction(st_tr, comp_offset=50, committed_end=200, earliest_post_tokens=1500, from_truncation=True)
    ev._apply_backscan_compaction(st_adv, 50, 100, 10, False)
    ev._update_velocity_delta(st_vel, 0, 0)
    d_zero = st_vel["last_velocity_delta"]
    ev._update_velocity_delta(st_vel, 1000, 400)
    cfg_vel = {"vel_delta": 30_000, "vel_cur": 300_000, "vel_steps": 50, "z3_tokens": 480_000, "z3_steps": 200, "z2_tokens": 350_000, "z2_steps": 120, "z1_tokens": 250_000, "z1_steps": 80}
    flags_hit, _, _ = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 130_000, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    flags_miss, _, _ = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 129_999, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    _, _, eff_ep = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 130_000, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 2}, 100_000, 1)
    assert (st_bs["last_actual_tokens"], st_bs["steps"] >= 1, st_bs["compaction_epoch"]) == (5000, True, 1)
    assert (0 < st_bs["checkpoint_byte_offset"] < st_bs["byte_offset"] == tp_big.stat().st_size, st_sp["last_actual_tokens"], typing.get_type_hints(ev._inspect_backscan_line)["return"] is not None) == (True, 333, True)
    assert (st_tr["compaction_epoch"], st_tr["epoch_baseline_tokens"], st_adv["compaction_epoch"], d_zero, st_vel["last_velocity_delta"]) == (1, 1500, 3, 0, 600)
    assert (flags_hit[1], flags_miss[1], eff_ep, ev._has_same_epoch_z3_latch({"compaction_epoch": 2, "z3_epoch": 2, "is_z3": True}, 2, 2)) == (True, False, 0, True)


def test_g2_fast_acs_reanchor_fallback_and_main(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation reanchor, L0 invocation, fallback no-transcript, and main() CLI."""
    from _internal.nk_hook_gate import pre_invocation as ev

    repo_ev, sub_tp, tp_main = _make_g2_repo(tmp_path, "repo_ev_main"), tmp_path / "sub_m.jsonl", tmp_path / "main_m.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    (repo_ev / ".wal").mkdir(parents=True)
    (repo_ev / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    _append_jsonl(tp_main, {"input_tokens": 380_000})
    r0 = ev._handle_preinvocation_eval([str(repo_ev)], str(tp_main), "c_rh", None, {}, {"checkpoint_byte_offset": 0, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 0}, {}, (False, False, False), (1000, 1, 0, 0), False)
    r_dup = ev._handle_preinvocation_eval([str(repo_ev)], str(tp_main), "c_rh", None, {}, {"checkpoint_byte_offset": 10, "reanchor_emitted_offset": 10, "reanchor_emitted_epoch": 1}, {}, (False, False, False), (1000, 1, 1, 1), False)
    r_off = ev._handle_preinvocation_eval([str(repo_ev)], str(tp_main), "c_rh", None, {}, {"checkpoint_byte_offset": 1, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 1}, {}, (False, False, False), (1000, 1, 1, 1), False)
    r_ep = ev._handle_preinvocation_eval([str(repo_ev)], str(tp_main), "c_rh", None, {}, {"checkpoint_byte_offset": 0, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 1}, {}, (False, False, False), (1000, 1, 1, 2), False)
    rc_unk, _, _ = call_script_main_captured(ev, ["--project-root", str(repo_ev)], stdin_text='{"hookEventName": "Unknown"}')
    rc_sub = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_sub", "--project-root", str(repo_ev), "--transcript", str(sub_tp)])
    rc_ev1 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo_ev), "--transcript", str(tp_main)])
    _append_jsonl(tp_main, {"input_tokens": 495_000})
    rc_ev2 = ev.main(["--event", "PostInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo_ev), "--transcript", str(tp_main)])
    assert (r0, r_dup, "[RULE-REHYDRATE]" in r_off.get("systemMessage", ""), "[RULE-REHYDRATE]" in r_ep.get("systemMessage", "")) == ({}, {}, True, True)
    assert ev._parse_fastguard_args(["--event=PostInvocation", "--native-contract", "--conversation-id=c1", "--transcript=t.jsonl", "--project-root=."]) == ("PostInvocation", True, "c1", "t.jsonl", ".")
    assert (rc_unk, rc_sub, rc_ev1, rc_ev2) == (0, 0, 0, 0)
    assert (ev._evaluate_fallback_no_transcript([str(repo_ev)], None, "PreInvocation", False), ev._evaluate_fallback_no_transcript([str(repo_ev)], "cid_fb", "PostInvocation", False)) == (0, 0)
    assert ("metadata" in ev._format_hook_output("m", "md", True)["injectSteps"][0]["systemMessage"], ev._format_hook_output("hi", None, False)) == (True, {"systemMessage": "hi"})


def test_g2_fast_acs_backscan_and_hydration(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Copre backscan split/slice, delta lines, hydration, velocity e cursor advance."""
    from _internal.nk_hook_gate import pre_invocation as ev

    acc = {"found_tokens": False, "found_compaction": False, "steps_post": 0, "latest_tokens": 0, "earliest_post_tokens": 0, "comp_offset": 0}
    ev._scan_backscan_slice(
        b'not_json\n{"source":"SYSTEM","type":"COMPACTION"}\n'
        b'{"type":"PLANNER_RESPONSE","input_tokens":50}\n'
        b'{"type":"GENERIC","source":"MODEL","content":"tool"}\n'
        b'{"type":"GENERIC","source":"MODEL","content":"thought"}\n'
        b'{"type":"GENERIC","source":"MODEL","content":"out"}\n'
        b'{"type":"SYSTEM_MESSAGE","source":"SYSTEM","content":"sys"}\n',
        0,
        acc,
    )
    st_bc, st_dl, st_hyd = {"checkpoint_byte_offset": 100, "compaction_epoch": 1, "epoch_baseline_tokens": 0}, {"compaction_epoch": 2}, {}
    ev._apply_backscan_compaction(st_bc, 50, 100, 500, False)
    delta_bytes = (
        b'{bad\n{"source":"SYSTEM","type":"COMPACTION"}\n'
        b'{"type":"PLANNER_RESPONSE","input_tokens":77}\n'
        b'{"type":"GENERIC","source":"MODEL","content":"t1"}\n'
        b'{"type":"GENERIC","source":"MODEL","content":"t2"}\n'
        b'{"type":"GENERIC","source":"MODEL","content":"t3"}\n'
        b'{"type":"SYSTEM_MESSAGE","source":"SYSTEM","content":"sys"}\n'
    )
    ev._process_delta_lines(delta_bytes, 0, len(delta_bytes) - 1, st_dl, consume_truncation_epoch=True)
    p_list, p_hyd, p_bad = tmp_path / "ev_list.json", tmp_path / "ev_hyd.json", tmp_path / "ev_bad_h.json"
    p_list.write_text("[1]", encoding="utf-8")
    p_hyd.write_text('{"last_prompt_sha":"abc","is_z3":true}', encoding="utf-8")
    p_bad.write_text("{bad", encoding="utf-8")
    ev._hydrate_extra_state(str(p_hyd), st_hyd)
    f_adv, f_big = tmp_path / "adv_ev.jsonl", tmp_path / "adv_big.jsonl"
    f_adv.write_bytes(b"abc")
    f_big.write_bytes(b"x" * 524300)
    for buf_in, off_in, end_in, exp_sp in (
        (b"no_nl", 0, 0, (0, b"no_nl", None, 0)),
        (b"a\nb\n", 10, 0, (14, b"a", b"b", 12)),
        (b"no_nl", 10, 50, (50, b"no_nl", None, 0)),
    ):
        assert ev._split_backscan_buf(buf_in, off_in, off_in, 0, end_in) == exp_sp
    for p_h in (None, str(p_list), str(p_bad)):
        assert ev._hydrate_extra_state(p_h, {}) is None
    for p_c, st_c in ((str(f_adv), {"byte_offset": 99}), (str(f_adv), {"byte_offset": 3}), (str(f_big), {"byte_offset": 0})):
        assert ev._advance_cursor(p_c, st_c) is None
    assert (st_bc["epoch_baseline_tokens"], acc["found_compaction"], acc["steps_post"], acc["latest_tokens"], st_dl["compaction_epoch"], st_dl["steps"]) == (500, True, 1, 50, 2, 1)
    assert (st_hyd["is_z3"], ev._has_same_epoch_z3_latch({"is_z3": True}, 1, 0)) == (True, False)
    assert (ev._init_fg_state_for_eval(str(tmp_path / "no_fg_ev.json"), {"epoch_baseline_tokens": 99})[0]["epoch_baseline_tokens"], ev._read_last_prompt_safe(str(tmp_path / "no_pr_ev.jsonl"))) == (99, "")


def test_g2_fast_acs_thresholds_cache_and_fallback_zones(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Copre thresholds disk cache, stdin payload e zone fallback eval."""
    from _internal.nk_hook_gate import pre_invocation as ev

    r = _make_g2_repo(tmp_path, "acs_th_r")
    (r / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield":{"z1_tokens":1000}}', encoding="utf-8")
    p_bad_th, p_warm = tmp_path / "bad_th_re.json", tmp_path / "warm_ev.json"
    p_bad_th.write_text("{bad", encoding="utf-8")
    p_warm.write_text('{"path":"x","mtime_ns":1,"size":2,"doc":{"a":1}}', encoding="utf-8")
    assert (ev._safe_persist_state(None, {}, None), ev._warm_thresholds_disk_cache(None, "no_c", (1, 1)), ev._warm_thresholds_disk_cache(str(p_bad_th), "no_c", (1, 1))) == (None, False, False)
    assert (ev._warm_thresholds_disk_cache(str(p_warm), "x", (1, 2)), isinstance(ev._find_first_threshold_stat([str(tmp_path / "no_th_root")]), tuple)) == (True, True)
    assert (ev._find_first_threshold_stat([str(r)])[0] is not None, ev._load_thresholds_with_disk_cache([str(r)], "generation")["z1_tokens"] > 0, ev._load_thresholds_with_disk_cache([str(r)], "generation")["z1_tokens"] > 0) == (True, True, True)
    assert (callable(ev.__getattr__("_read_anchor_meta")), ev._read_stdin_payload()[1], ev._evaluate_fallback_no_transcript([str(r)], "default_fb", "PreInvocation", False)) == (True, True, 0)
    assert (ev._eval_fallback_preinvocation({}, 260, {}, 1, False)["systemMessage"].startswith("[ACS-Z3"), ev._eval_fallback_preinvocation({}, 210, {}, 1, False)["systemMessage"].startswith("[ACS-Z2"), ev._eval_fallback_preinvocation({}, 160, {}, 1, False)["systemMessage"].startswith("[ACS-Z1"), ev._eval_fallback_preinvocation({}, 10, {}, 1, False)) == (True, True, True, {})


def test_g2_fast_acs_zone_eval_and_cli_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026][C-028][C-083] Copre zone eval action, postinvocation eval, hook format e main SystemExit."""
    from _internal.nk_hook_gate import pre_invocation as ev

    r = _make_g2_repo(tmp_path, "acs_th_r2")
    (r / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield":{"z1_tokens":1000}}', encoding="utf-8")
    assert (ev._format_hook_output("m", None, True), ev._format_hook_output("m", "md", False)) == ({"injectSteps": [{"systemMessage": {"systemMessage": "m"}}]}, {"systemMessage": "m", "metadata": {"user_markdown": "md"}})
    assert (ev._invoke_l0_gate(str(tmp_path / "no_l0.jsonl"), "cid_no", str(tmp_path), {"enforced_epoch": 1}, 1, [str(r)]), ev._maybe_pause_compact_z3([str(r)], "cid_no", {}, 1)) == (None, None)
    monkeypatch.setattr(ev, "_fg_attr", lambda k, d=None: (lambda *_a, **_k: None) if k == "_maybe_spawn_z2" else d)
    assert ev._handle_postinvocation_eval([str(r)], str(tmp_path), "c_pi", {}, {"z3_post_epoch": -1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": 9e99}, {"cooldown_s": 60.0}, (True, True), 500000, 200, 1, True) != {}
    assert ev._handle_postinvocation_eval([str(r)], str(tmp_path), "c_pi", {}, {"z2_last_spawn_epoch": 1, "z2_last_spawn_ts": 9e99}, {"cooldown_s": 60.0}, (False, True), 360000, 100, 1, True) == {}
    assert (ev._evaluate_transcript_event([str(r)], str(tmp_path / "no_tp_ev.jsonl"), "cid_ev1", None, str(r), "PreInvocation", True, {}), ev._evaluate_transcript_event([str(r)], str(tmp_path / "no_tp_ev.jsonl"), "cid_ev2", None, str(r), "PostInvocation", False, {})) == (0, 0)
    assert ev._apply_zone_eval_action([], [str(r)], str(tmp_path), "c_z", {}, {"z3_pre_epoch": -1}, {"cooldown_s": 60.0}, (True, True, True), 500_000, 200, 1) is not None
    assert (ev._apply_zone_eval_action([], [str(r)], str(tmp_path), "c_z", {}, {"z3_pre_epoch": 1}, {"cooldown_s": 60.0}, (True, True, True), 500_000, 200, 1), ev._apply_zone_eval_action([], [str(r)], str(tmp_path), "c_z", {}, {"z1_epoch": -1}, {"cooldown_s": 60.0}, (False, False, True), 260_000, 100, 1)) == (None, None)
    assert (ev._append_reanchor_and_resume([], [str(r)], "c_re", {"checkpoint_byte_offset": 10}, str(tmp_path), None, True, 0, 1), ev._handle_preinvocation_eval([str(r)], str(tmp_path), "c_hpi", str(tmp_path), {}, {"z1_epoch": -1}, {"cooldown_s": 60.0}, (False, False, True), (260_000, 100, 0, 1), True) != {}) == (None, True)
    with pytest.raises(SystemExit):
        ev.main(["--event", "Unknown"])
    with pytest.raises(SystemExit):
        ev._parse_fastguard_args(["--help"])


def test_g2_fast_z2_anchor_meta_and_wal(
    z2_anchor_mut_ws: Tuple[Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_anchors anchor meta parsing and tail reads."""
    from _internal.nk_hook_gate import pre_invocation_anchors as pia

    repo, _, _, _, _ = z2_anchor_mut_ws
    anc_meta = pia._read_anchor_meta([str(repo)], {}, conv_id="cid_z2", default_turn=0)
    meta: Dict[str, Any] = {"milestone_id": "", "ms_from_conv": False, "sess_ms_ts": None, "found_turn": False, "turn_val": 0}
    pia._apply_anchor_rec({"milestone": "M-R2", "turn": 3, "timestamp_ns": 1_700_000_000_000_000_000}, meta, True, "c1", False, 0, 50)
    anc_tail = tmp_path / "anc_tail.jsonl"
    anc_tail.write_bytes(b"trunc_prefix\n" + b'{"event":"OTHER"}\n' * 10)
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("---\nmilestone_anchor_id: M-PN-1\n---\n# PN\n", encoding="utf-8")
    meta_pn: Dict[str, Any] = {"milestone_id": "NK-ACS-AUTO", "ms_from_conv": False, "ms_ts": None}
    pia._prefer_patch_notes_ms(str(repo), "", meta_pn)
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "z2.wal").write_text("1", encoding="utf-8")
    wal_active = pia._has_active_wal([str(repo)])
    (repo / ".wal" / "z2.wal").unlink()
    assert (anc_meta, meta["milestone_id"], meta["turn_val"], meta_pn["milestone_id"], wal_active) == (("NK-PROMO-Z2", 2), "M-R2", 3, "M-PN-1", True)
    assert (pia._parse_anchor_iso_ts({"timestamp": "2026-11-26T10:00:00Z"}) is not None, pia._allow_anchor_turn({"conversation_id": "c1"}, "c1", True, False, 0), pia._allow_anchor_turn({"conversation_id": "other"}, "c1", True, False, 0)) == (True, True, False)
    assert (pia._find_promo_ms([], "CUR", None), len(pia._read_tail_bytes(str(anc_tail), anc_tail.stat().st_size, 30)) > 0, pia._read_tail_8k(str(tmp_path / "miss.jsonl"))) == ("CUR", True, None)


def test_g2_fast_z2_spawn_defer_and_zone_action(
    z2_anchor_mut_ws: Tuple[Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_anchors Z2 spawn/defer and Z3 zone eval action."""
    from _internal.nk_common import oracle_lock as aq
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_anchors as pia

    repo, _, l0_key_p, tp_l0, _ = z2_anchor_mut_ws
    lp_def = pia.record_deferred_z2_latch(str(repo), str(tp_l0), "cid_def", "M-DEF", 1, str(tmp_path / "handoff.py"), key_path=l0_key_p)
    sp_kw: List[Tuple[List[str], str]] = []
    busy = [True]
    monkeypatch.setattr(pia, "_resolve_handoff_script", lambda: str(repo / "scripts" / "nk_session_handoff.py"))
    monkeypatch.setattr(pia.subprocess, "Popen", lambda cmd, **kw: sp_kw.append((list(cmd), str(kw.get("cwd")))) or SimpleNamespace(pid=1))
    monkeypatch.setattr(pia, "_is_batch_mutex_busy", lambda _r: busy[0])
    pia._maybe_spawn_z2([str(repo)], str(tp_l0), "cid_z2_defer", {}, {"compaction_epoch": 2})
    latch_file = aq.resolve_queue_path(repo).parent / "deferred_z2_cid_z2_defer.json"
    latch_cid = json.loads(latch_file.read_text(encoding="utf-8"))["conv_id"]
    busy[0] = False
    pia._maybe_spawn_z2([str(repo)], str(tp_l0), "cid_z2", {}, {"compaction_epoch": 2}, cooldown_s=60.0)
    st_z3, msgs_z3 = {"z3_pre_epoch": -1}, []
    z3_md = ev._apply_zone_eval_action(msgs_z3, [str(repo)], str(tp_l0), "cid_z3_d", {}, st_z3, {"cooldown_s": 0.0}, (True, True, True), 300000, 150, 2)
    assert (lp_def.is_file(), latch_cid, len(sp_kw)) == (True, "cid_z2_defer", 2)
    assert ("NK-PROMO-Z2" in sp_kw[0][0], sp_kw[0][1], pia.maybe_pause_queue_for_compact([], "cid")) == (True, tempfile.gettempdir(), False)
    assert (z3_md is not None, len(msgs_z3)) == (True, 1)


def test_g2_fast_pia_anchors_promo_and_queue(tmp_path: Path) -> None:
    """[C-026][C-083] Copre anchor promo record parsing, tail read, mutex check e queue resume no-op."""
    from _internal.nk_hook_gate import pre_invocation_anchors as pia

    r = _make_g2_repo(tmp_path, "pia_ex_r")
    p_sm, p_bad = tmp_path / "pia_sm.jsonl", tmp_path / "pia_bada.jsonl"
    p_sm.write_bytes(b"a" * 50)
    p_bad.write_text("{bad\n", encoding="utf-8")
    for raw_pr in ("   ", "{bad", '{"event":"OTHER"}'):
        assert pia._parse_promo_rec(raw_pr) is None
    for prompt_r, ep_adv, z3_a in (("spiega", False, False), ("procedi", False, True), ("procedi", True, True)):
        assert pia.maybe_resume_queue_and_lanes_on_compact([str(r)], "cid_no", prompt_r, epoch_advanced=ep_adv, is_z3_active=z3_a) is False
    assert pia._find_promo_ms_with_ts(["2PC_ATOMIC_PROMOTION invalid", json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PR2", "timestamp": "2026-11-26T12:00:00Z"})], "M-CUR", None, from_conv=True)[0] == "M-PR2"
    assert (pia._read_patch_notes_frontmatter_meta(str(tmp_path / "no_pn_root")), pia._prefer_patch_notes_ms(str(r), "M-EXP", {"milestone_id": "X"})) == (("", None), None)
    assert (pia._read_tail_8k(p_sm.as_posix(), 100), pia._scan_anchor_candidate(str(p_bad), False, {"milestone_id": "", "found_turn": False}, None, False, "", 0, 5)) == (["a" * 50], None)
    assert (pia._anchor_done({"milestone_id": "M-1", "found_turn": True}, False), pia._refresh_lanes_for_roots(["", str(tmp_path)], "cid_no_l")) == (True, None)
    assert (pia._is_batch_mutex_busy([str(r), str(r)]), pia._defer_z2_on_busy([], str(tmp_path), "c1", {}, "h.py")) == (False, None)
    assert (pia._parse_anchor_iso_ts({"timestamp": "bad"}), pia._allow_anchor_turn({"conversation_id": ""}, "c1", False, False, 0)) == (None, True)
    assert (pia._extract_latest_promo(['{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"M1"}']), pia._load_acs_thresholds([str(tmp_path / "no_th_pia")])["z1_tokens"] > 0) == (("M1", None), True)


def test_g2_fast_l0_gate_confirm_and_exemptions(
    z2_anchor_mut_ws: Tuple[Path, Path, Path, Path, Path],
) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_l0 HMAC gate, prompt exemptions, and compact resume."""
    from _internal.nk_hook_gate import pre_invocation_anchors as pia, pre_invocation_l0 as l0

    repo, hooks_dir, l0_key_p, tp_l0, tp_prev = z2_anchor_mut_ws
    st_l0: Dict[str, Any] = {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}
    l0_msg = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 1)
    l0_replay = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 1)
    gate_f = hooks_dir / "l0_gate_cid_z2.json"
    signed_z2 = pia.write_signed_l0_gate(str(gate_f), {"turn_prompt_sha256": st_l0["enforced_prompt_sha256"]}, repo_root=str(repo), conv_id="cid_z2", key_path=str(l0_key_p))
    l0_signed_ok = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 3, root=str(repo))
    l0_loaded_ok = l0._load_verified_l0_gate(str(gate_f), st_l0["enforced_prompt_sha256"], conv_id="cid_z2", repo_root=str(repo), key_path=str(l0_key_p)) is not None
    gate_f.write_text(json.dumps(dict(signed_z2, extra_tamper=1)), encoding="utf-8")
    l0_loaded_bad = l0._load_verified_l0_gate(str(gate_f), st_l0["enforced_prompt_sha256"], conv_id="cid_z2", repo_root=str(repo), key_path=str(l0_key_p)) is None
    psha = l0._read_prev_non_confirm_sha(str(tp_prev))
    l0.write_signed_l0_gate(str(hooks_dir / "l0_gate_cid_r.json"), {"turn_prompt_sha256": psha, "fsm_state": "AWAIT_CONFIRM"}, repo_root=str(repo), conv_id="cid_r", key_path=str(l0_key_p))
    st_grant: Dict[str, Any] = {}
    l0._maybe_grant_on_confirm_turn(str(tp_prev), str(hooks_dir), "cid_r", str(repo), "procedi", st_grant)
    assert ("[RULE-00.6-ENFORCE]" in str(l0_msg), l0_replay, l0_signed_ok, l0_loaded_ok, l0_loaded_bad, st_grant["last_granted_prompt_sha"] == psha) == (True, None, None, True, True, True)
    assert (l0._is_unprohibited_write_line("Non devi scrivere; modifica il file"), l0._is_unprohibited_write_line("Non modificare nessun file.")) == (True, False)
    assert (l0._is_imperative_line("rm -rf /tmp/x", True), l0._is_imperative_line("rm -rf /tmp/x", False)) == (False, True)
    assert (l0._strip_xml_wrapper_fast("<SYSTEM_MESSAGE>m</SYSTEM_MESSAGE><USER_REQUEST>ciao</USER_REQUEST>"), l0._is_env_capsule_exempt("<env_capsule>ok</env_capsule>", "<env_capsule>ok</env_capsule>"), l0._is_diretto_exempt("!diretto verifica stato", "!diretto verifica stato")) == ("ciao", True, True)
    assert list(map(l0._is_l0_exempt_fast, ("genera handoff passivo", "/compact", "modifica", "procedi", "[3]"))) == [True, True, False, True, True]
    assert list(map(l0.is_compact_resume_prompt, ("procedi", "/compact procedi", "/compact", ""))) == [True, True, False, False]


def test_g2_fast_l0_grant_renewal_and_t12_tail(
    z2_anchor_mut_ws: Tuple[Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_l0 grant renewal, T12 handoff tail, and QA exemptions."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_hook_gate import cli_dispatch as cd, pre_invocation as ev, pre_invocation_l0 as l0

    hg_facade = load_nk_script_module("nk_hook_gate")
    repo, hooks_dir, l0_key_p, _, _ = z2_anchor_mut_ws
    clk = FakeClock(time.time())
    monkeypatch.setattr(time, "time", clk)
    tp_rn, st_rn = tmp_path / "tp_renew.jsonl", {}
    _append_jsonl(tp_rn, {"type": "USER_INPUT", "content": "aggiorna scripts/a.py"}, {"type": "USER_INPUT", "content": "procedi"})
    l0.write_signed_l0_gate(str(hooks_dir / "l0_gate_cid_rn.json"), {"turn_prompt_sha256": hashlib.sha256(b"aggiorna scripts/a.py").hexdigest(), "fsm_state": "AWAIT_CONFIRM", "brief_id": "IB-20261202-AABBCC"}, repo_root=str(repo), conv_id="cid_rn", key_path=str(l0_key_p))
    l0._maybe_grant_on_confirm_turn(str(tp_rn), str(hooks_dir), "cid_rn", str(repo), "procedi", st_rn)
    gid1 = sgs.verify_session_grant(repo, "cid_rn")["grant_id"]
    clk.advance(36000.0)
    exp_reason = sgs.verify_session_grant(repo, "cid_rn")["reason"]
    l0._maybe_grant_on_confirm_turn(str(tp_rn), str(hooks_dir), "cid_rn", str(repo), "procedi", st_rn)
    ver2 = sgs.verify_session_grant(repo, "cid_rn")
    sgs.revoke_session_grant(repo, "cid_rn", reason="user_stop")
    st_rn.pop("last_granted_expires_at", None)
    l0._maybe_grant_on_confirm_turn(str(tp_rn), str(hooks_dir), "cid_rn", str(repo), "procedi", st_rn)
    rev_reason = sgs.verify_session_grant(repo, "cid_rn")["reason"]
    raw_tail = b'bad\n{"type": "USER_INPUT", "content": "primo"}\n{"source": "MODEL", "content": "x"}\n'
    assert (exp_reason, ver2["valid"], ver2["grant_id"] != gid1, rev_reason) == ("grant_expired", True, True, "grant_revoked")
    assert (l0._scan_tail_chunk_for_user(io.BytesIO(raw_tail), len(raw_tail), len(raw_tail)), l0._has_direct_imperative_outside_fence("```bash\nrm -rf x\n```\nscrivi il file scripts/a.py"), l0._validate_t12_handoff_tail("handoff_v2: spoof", "handoff_v2: spoof", {"t12_framing_valid": True})) == ("primo", True, False)
    assert (ev._check_l0_gate_one_shot is l0._check_l0_gate_one_shot, "pre-invocation" in hg_facade._VALID_SUBCOMMANDS, callable(cd._handle_pre_invocation_cli)) == (True, True, True)
    assert (l0._is_qa_readonly_exempt_fast("come funziona?"), l0._is_qa_readonly_exempt_fast("modifica?"), l0._is_qa_readonly_exempt_fast("x; rm -rf /?")) == (True, False, False)
    assert (l0._validate_handoff_exempt_fast("[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]\n### 1. S\n- **Staging:** .staging/a.py\n[NK-ANCHOR:END:PASSIVE_STATE_HANDOFF]", "[nk-anchor:start:passive_state_handoff]\n### 1. s\n- **staging:** .staging/a.py\n[nk-anchor:end:passive_state_handoff]"), l0._is_menu_or_pure_exempt("0", "0")) == (True, True)


def test_g2_fast_l0_extract_and_exempt_guards() -> None:
    """[C-026][C-083] Copre estrazione user line ed esenzioni L0/handoff/diretto."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0

    for bad_ln in ("no_brace", "{bad", "[1]"):
        assert l0._extract_user_from_line(bad_ln) == ""
    assert (l0._is_qa_readonly_exempt_fast("[nk-anchor:x]"), l0._is_qa_readonly_exempt_fast("dove | grep?"), l0._extract_user_raw_text({"role": "user", "text": "ciao"})) == (False, False, "ciao")
    assert (len(l0._confirm_l0_phrases()) > 0, l0._is_env_capsule_exempt("<env_capsule>scrivi", "<env_capsule>scrivi"), l0._is_env_capsule_exempt("rm -rf /", "rm -rf /")) == (True, False, False)
    assert (l0._is_diretto_exempt("!diretto verifica | cat", "!diretto verifica | cat"), l0._is_unprohibited_write_line("Non scrivere nessun file"), l0._is_unprohibited_write_line("modifica il file scripts/a.py")) == (False, False, True)
    assert (l0._validate_t12_handoff_tail("SHA-256: bad", "sha-256: bad", {"t12_framing_valid": True}), l0._validate_handoff_exempt_fast("```py\nx", "```py\nx"), l0._strip_xml_wrapper_fast("<USER_REQUEST>  hi  </USER_REQUEST>")) == (False, False, "hi")
    assert (l0._is_user_l0_confirmation("procedi pure!"), l0._should_skip_grant_reissue({"last_granted_prompt_sha": "s1", "last_granted_brief_id": "B1"}, "s1", "B1")) == (True, True)


def test_g2_fast_l0_confirm_gate_state_transitions() -> None:
    """[C-026][C-083] Copre transizioni di stato confirm gate e resume/imperative checks."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0

    st_g, st_nc, st_cf, st_w, st_b = {}, {}, {}, {}, {"l0_pending_confirm_sha": "old"}
    l0._apply_confirm_gate_grant({"execution_lane": "l1", "fsm_state": "PENDING", "gate_mode": "NORMAL", "brief_id": "B1"}, "C:/no_r", "c_bad", "", st_g)
    l0._maybe_grant_on_confirm_turn("", "C:/no_h", "c1", "C:/no_r", "non confermo affatto", st_nc)
    l0._maybe_grant_on_confirm_turn("", "C:/no_h", "c1", "C:/no_r", "procedi", st_cf)
    l0._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM", "gate_mode": "NORMAL", "brief_id": "B2"}, "C:/no_r", "c1", "sha_x", st_w)
    l0._handle_verified_l0_gate({"fsm_state": "BYPASSED", "gate_mode": "ECHO"}, "C:/no_r", "c1", "sha_x", st_b)
    assert (st_g["active_execution_lane"], st_nc, st_cf["l0_pending_confirm_sha"], st_w["l0_pending_confirm_sha"], st_b["l0_pending_confirm_sha"]) == ("l1", {}, "", "sha_x", "")
    assert (hasattr(l0._aq_mod(), "sign_l0_gate_payload"), l0.is_compact_resume_prompt("/compact procedi"), l0.is_compact_resume_prompt("")) == (True, True, False)
    assert (l0._has_direct_imperative_outside_fence("- **Stato:** rm -rf /\n"), l0._strip_xml_wrapper_fast("<SYSTEM_MESSAGE>drop</SYSTEM_MESSAGE>hi")) == (True, "hi")
    assert (l0._is_user_l0_confirmation("Procedi con tutti i punti"), l0._is_user_l0_confirmation("Approvo e procedi"), l0._is_l0_exempt_fast("Procedi con tutti i punti"), l0._is_l0_exempt_fast("ok procedi")) == (True, True, True, True)


def test_g2_fast_l0_gate_file_and_big_transcript(tmp_path: Path) -> None:
    """[C-026][C-083] Copre file L0 gate JSON/tamper, one-shot enforce e big transcript backscan."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0

    d_tp = tmp_path / "l0_tp_d"
    d_tp.mkdir()
    (d_tp / "transcript_full.jsonl").write_text("x", encoding="utf-8")
    p_emp, p_prev, p_bad, p_mm, p_big_u, p_big_n = (tmp_path / n for n in ("l0_emp.jsonl", "l0_prev_ok.jsonl", "bad_l0_f.json", "mm_l0_f.json", "l0_big_u.jsonl", "l0_big_none.jsonl"))
    p_emp.write_text("", encoding="utf-8")
    p_prev.write_text('{"type":"USER_INPUT","content":"procedi"}\n{"type":"USER_INPUT","content":"modifica il file scripts/a.py"}\n', encoding="utf-8")
    p_bad.write_text("{bad", encoding="utf-8")
    p_mm.write_text('{"turn_prompt_sha256":"other"}', encoding="utf-8")
    p_big_u.write_text('{"type":"USER_INPUT","content":"early_u"}\n' + (('{"k":"' + ("x" * 200) + '"}\n') * 700), encoding="utf-8")
    p_big_n.write_text(('{"type":"MODEL","p":"' + ("y" * 220) + '"}\n') * 2300, encoding="utf-8")
    assert (l0._resolve_full_transcript_path(str(d_tp / "transcript.jsonl")).endswith("transcript_full.jsonl"), l0._read_last_user_prompt(str(p_emp))) == (True, "")
    assert (l0._read_prev_non_confirm_sha(str(tmp_path / "no_prev.jsonl")), len(l0._read_prev_non_confirm_sha(str(p_prev)))) == ("", 64)
    assert (not l0._is_confirm_grant_expired("C:/no_root", "c1", {"last_granted_expires_at": time.time() + 999}), isinstance(l0._is_confirm_grant_expired(str(tmp_path), "c_no", {}), bool)) == (True, True)
    assert l0._check_l0_gate_one_shot(str(tmp_path), "c1", str(tmp_path), {}, 1, last_prompt="procedi") is None
    assert l0._check_l0_gate_one_shot(str(tmp_path), "c1", str(tmp_path), {"enforced_prompt_sha256": hashlib.sha256(b"fai modifica").hexdigest(), "enforced_epoch": 1}, 1, last_prompt="fai modifica") is None
    assert "RULE-00.6-ENFORCE" in (l0._check_l0_gate_one_shot(str(tmp_path), "c1", str(tmp_path), {}, 1, last_prompt="fai modifica") or "")
    for bad_gf in (tmp_path / "no_l0_f.json", p_bad, p_mm):
        assert l0._load_verified_l0_gate(str(bad_gf), "s1") is None
    assert l0._find_verified_l0_gate(str(tmp_path), "c1", "s1", repo_root=str(tmp_path)) is None
    assert (l0._read_last_user_prompt(str(p_big_u)), l0._read_last_user_prompt(str(p_big_n))) == ("early_u", "")


def test_g2_fast_browser_loopback_state_edges(z2_anchor_mut_ws: Tuple[Path, Path, Path, Path, Path]) -> None:
    """[C-075][C-082] Verify browser_loopback_state URL checks, session grant/load/revoke, and CLI actions."""
    from _internal.nk_common import lane_leases as ll, session_grant_store as sgs
    from _internal.nk_hook_gate import browser_loopback_state as bls

    repo, _, sg_key, _, _ = z2_anchor_mut_ws
    for url_v, ports_v, exp_v in (
        ("http://127.0.0.1:8080/app", (8080,), (True, "ok")), ("http://localhost:3000/", None, (True, "ok")),
        (123, None, (False, "invalid_url_type")), ("http://127.0.0.1:8080/\x01", None, (False, "control_char_forbidden")),
        ("http://127.0.0.1:8080\\a", None, (False, "backslash_forbidden")), ("   ", None, (False, "empty_url")),
    ):
        assert bls.validate_loopback_url(url_v, allowed_ports=ports_v) == exp_v
    for url_v2, ports_v2, exp_v2 in (
        ("https://127.0.0.1:8080/", None, (False, "scheme_not_http")), ("http:///path", None, (False, "missing_netloc")),
        ("http://u:p@127.0.0.1:8080/", None, (False, "userinfo_forbidden")), ("http://[::1]:8080/", None, (False, "ipv6_forbidden")),
        ("http://127.0.0.1/", None, (False, "explicit_port_required")), ("http://127.0.0.1:08080/", None, (False, "explicit_port_required")),
    ):
        assert bls.validate_loopback_url(url_v2, allowed_ports=ports_v2) == exp_v2
    for url_v3, ports_v3, exp_v3 in (
        ("http://example.com:8080/", None, (False, "host_not_loopback")), ("http://127.0.0.1:80/", None, (False, "port_out_of_range")),
        ("http://127.0.0.1:65536/", None, (False, "invalid_port")), ("http://127.0.0.1:8080/", (9000,), (False, "port_not_allowed")),
        ("http://127.0.0.1:8080/", ("bad",), (False, "invalid_allowed_ports")),
    ):
        assert bls.validate_loopback_url(url_v3, allowed_ports=ports_v3) == exp_v3
    assert (bls._resolve_eff_conv_id("", {"conversationId": "c_pay"}), bls.load_browser_loopback_session(repo, "bad cid")) == ("c_pay", None)
    assert (bls.load_browser_loopback_session(repo, "cid_bl1", now=float("nan")), bls.revoke_browser_loopback_session(repo, "bad cid")) == (None, False)
    sgs.issue_session_grant(repo, "cid_bl1", "a" * 64, "b" * 64, key_path=sg_key)
    ll.register_runtime_lease(repo, lease_id="bl_l1", conversation_id="cid_bl1", pid=os.getpid(), ports=[8123])
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_bad_cid = bls.handle_browser_loopback_cli(SimpleNamespace(conversation_id="default_x", action="status"), repo)
            rc_grant = bls.handle_browser_loopback_cli(SimpleNamespace(conversation_id="cid_bl1", action="grant", ports="8123", ttl_sec="60", lease_id="bl_l1"), repo)
            rc_stat = bls.handle_browser_loopback_cli(SimpleNamespace(conversation_id="cid_bl1", action="status"), repo)
            rc_rev = bls.handle_browser_loopback_cli(SimpleNamespace(conversation_id="cid_bl1", action="revoke"), repo)
            rc_unk = bls.handle_browser_loopback_cli(SimpleNamespace(conversation_id="cid_bl1", action="bogus"), repo)
        assert (rc_bad_cid, rc_grant, rc_stat, rc_rev, rc_unk) == (2, 0, 0, 0, 2)
    finally:
        ll.release_runtime_lease("bl_l1")


def test_g2_fast_bls_cid_port_and_session_tamper() -> None:
    """[C-075][C-082] Copre validazione cid/port/ttl e tampering/scadenza sessioni browser_loopback_state."""
    from _internal.nk_hook_gate import browser_loopback_state as bls

    rh, kb = "h", b"z" * 32
    for bad_c in (" default_1", "default_1"):
        with pytest.raises(ValueError):
            bls._validate_clean_cid(bad_c)
    for bad_p in ("8080", [True], [80], []):
        with pytest.raises(ValueError):
            bls._validate_ports(bad_p)
    with pytest.raises(ValueError):
        bls._validate_grant_ttl(True)
    with pytest.raises(ValueError):
        bls._validate_grant_ttl(0.0)
    for sess_in in ("not_dict", {"schema_version": "bad"}, {"schema_version": bls._SCHEMA_VERSION, "conv_id": "c", "repo_hash12": rh, "lease_id": 1}, {"schema_version": bls._SCHEMA_VERSION, "conv_id": "c", "repo_hash12": rh, "lease_id": "l", "hmac_sha256": "zz"}):
        assert bls._validate_loaded_session(sess_in, "c", rh, kb, 10.0) is None
    for pay_f, now_t in (({"issued_at": "bad", "ttl_sec": 10.0, "expires_at": 20.0}, 15.0), ({"issued_at": 10.0, "ttl_sec": 999999.0, "expires_at": 20.0}, 15.0), ({"issued_at": 100.0, "ttl_sec": 60.0, "expires_at": 160.0}, 10.0), ({"issued_at": 10.0, "ttl_sec": 60.0, "expires_at": 70.0, "allowed_ports": "not_list"}, 20.0), ({"issued_at": 10.0, "ttl_sec": 60.0, "expires_at": 70.0, "allowed_ports": [80]}, 20.0)):
        doc = {"schema_version": bls._SCHEMA_VERSION, "conv_id": "c", "repo_hash12": rh, "lease_id": "l", **pay_f}
        assert bls._validate_loaded_session({**doc, "hmac_sha256": bls._compute_session_hmac(doc, kb)}, "c", rh, kb, now_t) is None
    ok_doc = {"schema_version": bls._SCHEMA_VERSION, "conv_id": "c", "repo_hash12": rh, "lease_id": "l", "issued_at": 10.0, "ttl_sec": 60.0, "expires_at": 70.0, "allowed_ports": [8123]}
    assert bls._validate_loaded_session({**ok_doc, "hmac_sha256": bls._compute_session_hmac(ok_doc, kb)}, "c", rh, kb, 20.0)["allowed_ports"] == [8123]
    u_errs = list(map(lambda u: bls.validate_loopback_url(u)[1], (123, "http://a\nb", "http://a\\b", "", "https://localhost:8080", "http://user@localhost:8080", "http://[::1]:8080", "http://localhost:080")))
    assert u_errs[:4] == ["invalid_url_type", "control_char_forbidden", "backslash_forbidden", "empty_url"]
    assert u_errs[4:] == ["scheme_not_http", "userinfo_forbidden", "ipv6_forbidden", "explicit_port_required"]


def test_g2_fast_bls_browser_tool_and_mcp_gates() -> None:
    """[C-075][C-082] Copre check_browser_tool_gate, check_browser_mcp_gate, port checks e CLI grant."""
    from _internal.nk_hook_gate import browser_loopback_state as bls

    for allowed_p, exp_reason in (([80], "invalid_allowed_ports"), ([8080], "ok"), ([9000], "port_not_allowed")):
        assert bls._check_port_against_allowed(8080, allowed_p)[1] == exp_reason
    for ports_s, ttl_s, exp_rc in (("", "", 2), ("bad", "", 2), ("8080", "60", 2)):
        assert bls._handle_cli_grant(SimpleNamespace(ports=ports_s, ttl_sec=ttl_s), Path("C:/no_bls_r"), "c1") == exp_rc
    for srv, tool, args_m, pay_m, exp_m in (
        ("other_mcp", "read_file", {}, None, None),
        ("puppeteer", "puppeteer_navigate", {}, {"context": {"caller": {"is_subagent": True}}}, "BROWSER_LEAF_SUBAGENT_DENIED"),
        ("puppeteer", "puppeteer_navigate", {}, None, "BROWSER_LOOPBACK_SESSION_REQUIRED"),
        ("puppeteer", "puppeteer_screenshot", {"url": "https://evil.com:8080"}, None, "BROWSER_URL_DENIED"),
        ("puppeteer", "puppeteer_evaluate", {}, None, "BROWSER_MCP_TOOL_DENIED"),
        ("puppeteer", "unknown_noop_tool", {}, None, "BROWSER_LOOPBACK_SESSION_REQUIRED"),
    ):
        res_m = bls.check_browser_mcp_gate(srv, tool, args_m, Path("C:/no_bls_r"), "c1", payload=pay_m)
        assert (res_m["reason_code"] if isinstance(res_m, dict) else res_m) == exp_m
    assert len(bls._extract_embedded_urls_from_text("see http://evil.com/x. and localhost:8080")) == 2
    assert (bls._parse_cli_ports("8080, 8081"), bls._parse_cli_ttl("") > 0, bls._parse_cli_ttl("120")) == ([8080, 8081], True, 120.0)
    assert (bls._has_verified_human_grant(Path("C:/no_bls_r"), "c_no_gr")[0], bls._find_matching_port_lease(Path("C:/no_bls_r"), "c_no_l", [8080], "")) == (False, None)
    assert bls.check_browser_tool_gate("open_browser_url", {"url": "http://127.0.0.1:8080"}, Path("C:/no_bls_r"), "c1", payload={"context": {"caller": {"is_subagent": True}}})["reason_code"] == "BROWSER_LEAF_SUBAGENT_DENIED"
    assert bls.check_browser_tool_gate("open_browser_url", {}, Path("C:/no_bls_r"), "c_no_s")["reason_code"] == "BROWSER_LOOPBACK_SESSION_REQUIRED"
    assert bls.check_browser_mcp_gate("puppeteer", "puppeteer_screenshot", {}, Path("C:/no_bls_r"), "c1") == {}
    assert bls._extract_all_urls({"nested": [{"url": "http://127.0.0.1:8080"}, "see http://127.0.0.1:9000", 42], "task": "open http://127.0.0.1:3000", "skip": None}, include_task_text=True)[0] == ["http://127.0.0.1:8080"]
    assert bls._resolve_eff_conv_id("", {"conversationId": "cid_b_eff"}) == "cid_b_eff"
