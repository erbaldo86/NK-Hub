# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: Hook Gates, Turbo Policy, Orchestration Gate, Integrity & CLI Dispatch (C-023..C-026, C-030, C-075, C-076, C-082, C-083)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from operator import itemgetter
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, load_nk_script_module

from tests.fakes.sovereign_fakes import FakeClock, FakeHostEnv

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in ("scripts/pkg", "tests", ".agents/skills/sk", "nk_tracking/anchor", "nk_tracking/tensor_sessions/lanes", "nk_genome/configs", "nk_genome/plans", ".staging/scripts"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    for w_root, w_dirs, w_files in os.walk(repo, topdown=False):
        for w_fn in w_files:
            os.utime(os.path.join(w_root, w_fn), (1_700_000_000.0, 1_700_000_000.0))
        for w_dn in w_dirs:
            os.utime(os.path.join(w_root, w_dn), (1_700_000_000.0, 1_700_000_000.0))
    os.utime(repo, (1_700_000_000.0, 1_700_000_000.0))
    return repo


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


@pytest.fixture
def lwg_repo_ws(tmp_path: Path) -> Iterator[Tuple[Path, Path]]:
    """Prepara repo lane_write_guard con lane_a/lane_b e junction su input JSON."""
    from _internal.nk_common import lane_registry as lr

    repo = _make_g2_repo(tmp_path, "repo_lwg")
    (repo / ".staging" / "lanes" / "lane_a" / "nk_genome" / "plans").mkdir(parents=True)
    lr.register_lane(repo, "lane_a", "cid_a")
    lr.register_lane(repo, "lane_b", "cid_b")
    j_tgt, j_inp = tmp_path / "j_tgt_lwg", tmp_path / "j_inp_lwg"
    j_tgt.mkdir()
    (j_tgt / "x.json").write_text('{"ok": true}', encoding="utf-8")
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(j_tgt), str(j_inp))
    else:
        j_inp.symlink_to(j_tgt, target_is_directory=True)
    try:
        yield repo, j_inp
    finally:
        lr.release_lane(repo, "lane_a", None, force=True)
        lr.release_lane(repo, "lane_b", None, force=True)
        if j_inp.is_symlink() or j_inp.exists():
            if sys.platform == "win32":
                os.rmdir(str(j_inp))
            else:
                j_inp.unlink(missing_ok=True)


@pytest.fixture
def tpg_home_ws(tmp_path: Path, isolated_ex06_root: Path, isolated_nk_env: Path) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Prepara home/brain/skill/ex06 isolati per turbo_policy_guard."""
    del isolated_nk_env
    repo = _make_g2_repo(tmp_path, "repo_tpg")
    home = tmp_path / "home_u"
    (home / ".gemini" / "antigravity").mkdir(parents=True)
    gov_key = isolated_ex06_root / "governance_hmac.key"  # gitleaks:allow
    gov_key.write_bytes(b"k" * 32)
    brain_root = home / ".gemini" / "antigravity" / "brain"
    child_tp = brain_root / "child_c1" / ".system_generated" / "logs" / "transcript.jsonl"
    child_tp.parent.mkdir(parents=True)
    child_tp.write_text(json.dumps({"step_index": 0, "source": "SYSTEM", "content": "<SYSTEM_MESSAGE><subagent_reminder> sender=parent_p1</SYSTEM_MESSAGE>"}) + "\n", encoding="utf-8")
    skill_dir = home / ".gemini" / "antigravity" / "builtin" / "skills" / "native_swarm"
    skill_dir.mkdir(parents=True)
    skill_f = skill_dir / "SKILL.md"
    skill_f.write_text("# skill\n", encoding="utf-8")
    return repo, home, gov_key, brain_root, skill_dir, skill_f


@pytest.fixture(scope="module")
def tpg_home_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Versione scope=module di tpg_home_ws per i test turbo_policy_guard read-only."""
    base = tmp_path_factory.mktemp("tpg_home")
    repo = _make_g2_repo(base, "repo_tpg")
    home = base / "home_u"
    (home / ".gemini" / "antigravity").mkdir(parents=True)
    gov_key = base / "ex06_root" / "governance_hmac.key"
    gov_key.parent.mkdir(parents=True, exist_ok=True)
    gov_key.write_bytes(b"k" * 32)
    brain_root = home / ".gemini" / "antigravity" / "brain"
    child_tp = brain_root / "child_c1" / ".system_generated" / "logs" / "transcript.jsonl"
    child_tp.parent.mkdir(parents=True)
    child_tp.write_text(json.dumps({"step_index": 0, "source": "SYSTEM", "content": "<SYSTEM_MESSAGE><subagent_reminder> sender=parent_p1</SYSTEM_MESSAGE>"}) + "\n", encoding="utf-8")
    skill_dir = home / ".gemini" / "antigravity" / "builtin" / "skills" / "native_swarm"
    skill_dir.mkdir(parents=True)
    skill_f = skill_dir / "SKILL.md"
    skill_f.write_text("# skill\n", encoding="utf-8")
    return repo, home, gov_key, brain_root, skill_dir, skill_f


@pytest.fixture
def jio_junc_dir(tmp_path: Path) -> Iterator[Tuple[Path, Path]]:
    """Crea una junction Win32 temporanea per test reparse di json_io."""
    tgt, junc = tmp_path / "j_tgt_jio", tmp_path / "j_link_jio"
    tgt.mkdir()
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(tgt), str(junc))
    else:
        junc.symlink_to(tgt, target_is_directory=True)
    try:
        yield tgt, junc
    finally:
        if junc.is_symlink() or junc.exists():
            if sys.platform == "win32":
                os.rmdir(str(junc))
            else:
                junc.unlink(missing_ok=True)


@pytest.fixture
def stop_se_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Prepara workspace stop_evidence con anchors, key HMAC e transcript."""
    repo = _make_g2_repo(tmp_path, "repo_se")
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    (repo / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l_w3" / "scripts").mkdir(parents=True)
    ok_f = repo / ".staging" / "lanes" / "l_w3" / "scripts" / "ok.py"
    ok_f.write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "cid_loc").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_loc" / "session_anchor.jsonl", {"milestone_id": "M-NEW", "turn": 3, "timestamp_ns": 9_000})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp_ns": 1_000})
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    for k_env in ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH"):
        kp = Path(os.environ[k_env])
        kp.parent.mkdir(parents=True, exist_ok=True)
        kp.write_bytes(b"q" * 32)
    tp_se, sub_tp = tmp_path / "tp_se.jsonl", tmp_path / "sub_stop.jsonl"
    tp_se.write_text(json.dumps({"usage": {"input_tokens": 300, "cache_read_tokens": 25}}) + "\n", encoding="utf-8")
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>x"}) + "\n", encoding="utf-8")
    return repo, ok_f, hooks_d, Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"]), tp_se, sub_tp


@pytest.fixture(scope="module")
def stop_se_tpl(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, Path]:
    """Crea una sola volta per modulo il template workspace stop_evidence."""
    base = tmp_path_factory.mktemp("stop_se_tpl")
    repo = _make_g2_repo(base, "repo_se")
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    (repo / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l_w3" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_w3" / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "cid_loc").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_loc" / "session_anchor.jsonl", {"milestone_id": "M-NEW", "turn": 3, "timestamp_ns": 9_000})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp_ns": 1_000})
    tp_se, sub_tp = base / "tp_se.jsonl", base / "sub_stop.jsonl"
    tp_se.write_text(json.dumps({"usage": {"input_tokens": 300, "cache_read_tokens": 25}}) + "\n", encoding="utf-8")
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>x"}) + "\n", encoding="utf-8")
    return repo, tp_se, sub_tp


@pytest.fixture
def stop_se_ro_ws(stop_se_tpl: Tuple[Path, Path, Path]) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Fornisce il workspace stop_evidence in sola lettura con hooks_d per-test."""
    repo, tp_se, sub_tp = stop_se_tpl
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    ok_f = repo / ".staging" / "lanes" / "l_w3" / "scripts" / "ok.py"
    return repo, ok_f, hooks_d, Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"]), tp_se, sub_tp


@pytest.fixture
def stop_se_mut_ws(tmp_path: Path, stop_se_tpl: Tuple[Path, Path, Path]) -> Tuple[Path, Path, Path, Path, Path, Path]:
    """Clona dal template il workspace stop_evidence per i test mutanti e prepara le chiavi."""
    repo_tpl, tp_se, sub_tp = stop_se_tpl
    repo = tmp_path / "repo_se"
    shutil.copytree(repo_tpl, repo)
    ok_f = repo / ".staging" / "lanes" / "l_w3" / "scripts" / "ok.py"
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    for k_env in ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH"):
        kp = Path(os.environ[k_env])
        kp.parent.mkdir(parents=True, exist_ok=True)
        kp.write_bytes(b"q" * 32)
    return repo, ok_f, hooks_d, Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"]), tp_se, sub_tp


def test_g2_fast_lwg_2pc_and_flags(lwg_repo_ws: Tuple[Path, Path], tmp_path: Path) -> None:
    """[C-024][C-025] Verify lane_write_guard 2PC staging-dir ownership, tensor_rsi --input, and CLI flag parsing."""
    from _internal.nk_hook_gate import lane_write_guard as lwg

    repo, j_inp = lwg_repo_ws
    ext = lambda _w, r: [r]
    for fl in ("--promote-staging", "--commit-train", "--quarantine-staging", "--consolidate-sublanes"):
        assert lwg.check_cli_conv_id_and_lane_ownership(f"python scripts/win32_2pc_engine.py {fl} --staging-dir .staging/lanes/lane_b", repo, "cid_a", ext)["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --stage-dir .staging/lanes/../lanes/lane_b", repo, "cid_a", ext)["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --staging-dir .staging/lanes/lane_a", repo, "cid_a", ext) == {}
    inp_ok_f = tmp_path / "claim_ok.json"
    inp_ok_f.write_text('{"child_cid":"cid_a","claim_secret":"sec"}', encoding="utf-8")
    for cmd, exp in (
        ('python scripts/tensor_rsi.py --step lane-register --input \'{"owner_cid":"cid_b"}\'', "LANE_OWNERSHIP_DENIED"),
        ("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input '{bad'", "LANE_OWNERSHIP_DENIED"),
        ("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input missing.json", "LANE_OWNERSHIP_DENIED"),
        ('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_a","claim_secret":"sec"}\'', "OK"),
        (f'python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input "{inp_ok_f}"', "OK"),
    ):
        assert lwg.check_cli_conv_id_and_lane_ownership(cmd, repo, "cid_a", ext).get("reason_code", "OK") == exp
    with pytest.raises(ValueError):
        lwg.extract_promote_lane_and_staging(["win32_2pc_engine.py", "--lane-id", "l1", "--parent-lane", "l2"])
    with pytest.raises(ValueError):
        lwg._collect_promote_target_pairs("python scripts/win32_2pc_engine.py 'unclosed", repo, False, ext)
    lanes_p, parents_p, stagings_p = [], [], []
    nxt_p = lwg._handle_flag_pair(["--parent-lane=p1"], 0, "--parent-lane=p1", "--parent-lane=p1", lanes_p, parents_p, stagings_p)
    assert (nxt_p, parents_p) == (1, ["p1"])
    assert [lwg._advance_promote_skip_flag(f, 10) for f in ("--lane-id", next(iter(lwg._SKIP_2PC_FLAGS)), "--lane-id=l1", "--other")] == [12, 12, 11, None]
    assert lwg._parse_tensor_input_json(str(j_inp / "x.json"), [tmp_path])[1].startswith("reparse_point_input:")
    assert lwg._parse_tensor_input_json("", [tmp_path])[1] == "empty_tensor_input"
    assert lwg._scan_promote_flags(["win32_2pc_engine.py", "--milestone", "M1", "--lane-id=la", "--staging-dir", ".staging/lanes/la"])[0] == ["la"]
    assert lwg.extract_promote_lane_id(["win32_2pc_engine.py", "--lane-id", "la_1"]) == "la_1"
    assert lwg._extract_cli_flag_vals(["--step=intake", "--step", "status"], ("--step",)) == ["intake", "status"]


def test_g2_fast_lwg_sublanes_plans_and_shell(tmp_path: Path) -> None:
    """[C-024][C-025] Verify lane_write_guard sublane consolidation, plan paths, shell lane writes, and 2PC args."""
    from _internal.nk_hook_gate import lane_write_guard as lwg

    repo = _make_g2_repo(tmp_path, "repo_lwg2")
    (repo / ".staging" / "lanes" / "lane_a" / "nk_genome" / "plans").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "s1.json").write_text('{"accepted":false}', encoding="utf-8")
    assert lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "lane_a" / "nk_genome" / "plans" / "other.md", repo, "cid_a")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_x.md", repo, "c1")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert lwg.check_lane_write_authorization(repo / "other" / "a.py", repo, "c1") == {}
    assert list(map(lambda s: lwg._check_staged_lane_plan_subpath(("nk_genome", "plans", s), "l1").get("reason_code"), ("other.md", "l1.md"))) == ["LANE_OWNERSHIP_DENIED", None]
    assert lwg._check_tensor_register_owner(["--owner-cid", "other"], {}, "cid_me")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert lwg._verify_single_sublane_entry(repo, repo / "scripts", "par", "cid_me") == {}
    assert lwg._check_consolidate_sublanes_gate(repo, "bad/id", "c1")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert list(map(lambda f: lwg._verify_sublane_tensor_if_needed(repo, repo, "s1", f).get("reason_code"), (True, False))) == [None, "ACTIVE_TENSOR_SESSION_UNAPPROVED"]
    assert lwg._validate_2pc_staging_arg(repo, "   ", "c1") == (None, {})
    assert lwg._validate_2pc_staging_arg(repo, "../bad", "c1")[1]["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert lwg._collect_promote_target_pairs("python -c 'x=1'", repo, True, lambda _w, rt: [rt]) == [(repo, None, None)]
    for cmd, code in (("python -c 'unclosed", "MALFORMED_SHELL_QUOTES"), ("echo hi > .staging/lanes/lane_other/a.py", "LANE_OWNERSHIP_DENIED")):
        assert lwg.check_shell_lane_write_authorization(cmd, repo, "cid_a")["reason_code"] == code
    assert lwg._check_inline_python_lane_seg("python -c 'unclosed", repo, "c1")["reason_code"] == "MALFORMED_SHELL_QUOTES"
    assert lwg._check_inline_python_lane_seg('python -c "open(\'scripts/a.py\', \'w\')"', repo, "c1")["decision"] == "deny"
    assert list(map(lambda c: len(lwg._collect_shell_lane_write_candidates(c, repo)), ("Set-Content .staging/lanes/la/a.py x", "echo hi > .staging/lanes/l1/a.py"))) == [1, 1]


def _mk_junc_or_sym(tgt: Path, link: Path) -> None:
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(tgt), str(link))
    else:
        link.symlink_to(tgt, target_is_directory=True)


def _rm_junc_or_sym(link: Path) -> None:
    if link.is_symlink() or link.exists():
        if sys.platform == "win32":
            os.rmdir(str(link))
        else:
            link.unlink(missing_ok=True)


def test_g2_fast_lwg_provenance_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-025] Verify lane_write_guard transcript provenance, lease expiry, and reparse escape."""
    from _internal.nk_common import lane_registry as lr, transcript_guards as tg
    from _internal.nk_hook_gate import lane_write_guard as lwg

    repo = _make_g2_repo(tmp_path, "repo_prov")
    tp_41, tp_ok, tp_usr = tmp_path / "tp41.jsonl", tmp_path / "tpok.jsonl", tmp_path / "tpu.jsonl"
    _append_jsonl(tp_41, *([{"source": "USER", "content": "hi"}] * 40), {"source": "SYSTEM", "content": "<swarm_worker>"})
    _append_jsonl(tp_ok, {"source": "SYSTEM", "content": "<SYSTEM_MESSAGE>[Message] sender=cid_own\n<swarm_worker>"})
    _append_jsonl(tp_usr, {"source": "USER", "content": "[Message] sender=cid_own"})
    clk = FakeClock(1_750_000_000.0)
    monkeypatch.setattr(lr.time, "time", clk)
    lr.register_lane(repo, "l_sw", "cid_own", lease_ttl_sec=30.0, base_repo_seq=0)
    try:
        acc1 = lr.verify_lane_access(repo, "l_sw", "cid_wrk", transcript_path=tp_ok)
        lwg_ok = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "l_sw" / "scripts" / "a.py", repo, "cid_wrk", transcript_path=str(tp_ok))
        clk.advance(120.0)
        acc_exp = lr.verify_lane_access(repo, "l_sw", "cid_wrk", transcript_path=tp_ok)
    finally:
        lr.release_lane(repo, "l_sw", None, force=True)
    j_tgt, j_lane = tmp_path / "j_lwg_t", repo / ".staging" / "lanes" / "j_esc"
    j_tgt.mkdir()
    j_lane.parent.mkdir(parents=True, exist_ok=True)
    _mk_junc_or_sym(j_tgt, j_lane)
    try:
        rep_esc = lwg.check_shell_lane_write_authorization("Set-Content .staging/lanes/j_esc/scripts/a.py x", repo, "cid_me")["reason_code"]
    finally:
        _rm_junc_or_sym(j_lane)
    assert (tg.is_subagent_transcript_head(tp_41, max_non_empty=40), tg.is_subagent_transcript_head(tp_41, max_non_empty=41)) == (False, True)
    assert (tg.extract_verified_parent_sender_cid(tp_ok), tg.extract_verified_parent_sender_cid(tp_usr)) == ("cid_own", None)
    assert (acc1, lwg_ok, acc_exp) == ((True, "verified_transcript_provenance"), {}, (False, "lane_expired"))
    assert rep_esc == "LANE_OWNERSHIP_DENIED"
    assert lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "absent_la" / "a.py", repo, "c1")["reason_code"] == "LANE_OWNERSHIP_DENIED"


def test_g2_fast_wg_patch_notes_and_shell_targets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023][C-024][C-075][C-076][C-082] Verify write_gate PATCH_NOTES, LocalAppData, direct paths, and shell targets."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_wg")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "PATCH_NOTES.md").write_text("# Root Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    pn, empty_pn = repo / "nk_genome" / "PATCH_NOTES.md", tmp_path / "empty_pn.md"
    old_pn = pn.read_text(encoding="utf-8")
    empty_pn.write_text("", encoding="utf-8")
    lapp = os.environ.get("LOCALAPPDATA") or str(tmp_path / "wg_la")
    monkeypatch.setenv("LOCALAPPDATA", lapp)
    monkeypatch.setenv("XDG_DATA_HOME", lapp)
    assert list(map(lambda sub: wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": os.path.join(lapp, *sub)}}, repo, False, "", "", "")["decision"], (("nk_hub", "k.key"), ("nk_holdout", "c.py")))) == ["deny", "deny"]
    for rel, exp in (("tests/a.py:hidden", "deny"), (".staging/scripts/a.py", "allow"), (".staging/new_mod.py", "allow")):
        assert wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / rel)}}, repo, False, "", "", "").get("decision", "allow") == exp
    assert list(map(lambda a: wg._check_patch_notes_prepend(*a), ((tmp_path / "no_pn.md", {}, [], ""), (pn, {}, [{"TargetContent": "## `[1.0.0]` Init", "ReplacementContent": "## `[1.1.0]` New\n- x\n\n## `[1.0.0]` Init"}], ""), (pn, {}, [], old_pn + "\n## `[1.1.0]` Next\n"), (empty_pn, {}, [], "")))) == [{}, {}, {}, {}]
    assert list(map(lambda a: wg._check_patch_notes_prepend(*a)["decision"], ((pn, {"TargetContent": "## `[1.0.0]` Init"}, [], "wiped"), (pn, {}, [], "wipe_all")))) == ["deny", "deny"]
    assert (wg._simulate_patch_notes_chunks("old", ["bad_item", {"TargetContent": "", "ReplacementContent": "## `[2.0]` New"}]), wg._simulate_patch_notes_chunks("A\nB", ["skip", {"TargetContent": "B", "ReplacementContent": "C"}]), wg._simulate_patch_notes_chunks("A\nB", [{"TargetContent": "", "ReplacementContent": "ALL"}]), wg._simulate_patch_notes_edit("A\nB", {"TargetContent": "B", "ReplacementContent": "C"}, [], "")) == ("## `[2.0]` New", "A\nC", "ALL", "A\nC")
    outside_non_ws = "D:/outside_non_ws/a.txt" if sys.platform == "win32" else "/outside_non_ws/a.txt"
    assert (wg._classify_direct_file_write_target("NK Proget/Online/a.py", repo, {}, [], "", "")["reason_code"], wg._classify_direct_file_write_target("misc_unlisted.txt", repo, {}, [], "", "")["decision"], wg._classify_direct_file_write_target(outside_non_ws, repo, {}, [], "", "")) == ("NK_PROGET_ONLINE_READONLY", "deny", {})


def test_g2_fast_wg_shell_targets_and_precond(tmp_path: Path) -> None:
    """[C-023][C-024][C-075][C-076][C-082] Verify write_gate shell write targets, candidate paths, and preconditions."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_wg_sh")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    tok_out: List[str] = []
    wg._iter_safe_non_inline_tokens([("python", "python", False), ("scripts/win32_2pc_engine.py", "scripts/win32_2pc_engine.py", False), ("--value", "--value", False), ("ignored", "ignored", False), ("--flag", "--flag", False), ("scripts/b.py", "scripts/b.py", False)], set(), repo, tok_out.append)
    assert tok_out == ["scripts/b.py"]
    assert wg._is_ro_fast_gate_bypassed_args("read_resource", {"Uri": "x"}) is True
    assert wg._extract_write_inputs({"ReplacementChunks": [{"ReplacementContent": "line1"}]}, "", "", "")[3] == "line1"
    assert list(map(lambda ti: wg._handle_write_gate({"tool_name": ti[0], "tool_input": ti[1]}, repo, False, "", "", "c1")["decision"], (("run_command", {"TargetFile": str(repo / ".staging" / "ok.py"), "CommandLine": "Set-Content scripts/evil.py x"}), ("write_to_file", {"TargetFile": str(repo / "scripts" / "evil.py"), "CommandLine": "echo ok"})))) == ["deny", "deny"]
    assert list(map(lambda c: wg._has_unauthorized_shell_write(c, repo), ("Set-Content tests/test_x.py x", "rg hello scripts/"))) == [True, False]
    assert list(map(wg._looks_like_write_path_candidate, ("https://x.com", "scripts/a.py", "README.md"))) == [False, True, True]
    assert wg._extract_path_prefix_arg("--out=a.py") is None
    assert wg._classify_non_redirection_write_targets("Set-Content $dyn_p x", repo)["decision"] == "deny"
    outside_wg_cmd = "Set-Content C:/outside_wg/a.py x" if sys.platform == "win32" else "Set-Content /outside_wg/a.py x"
    assert wg._classify_non_redirection_write_targets(outside_wg_cmd, repo, strict_external=True)["reason_code"] == "EXTERNAL_WRITE_DENIED"
    assert list(map(lambda a: wg._first_present_arg(*a), (({"target": None}, ("target",), "d"), ({}, ("a",), "d")))) == ["", "d"]
    assert list(map(wg._is_pure_consolidate_merge_only_cmd, ("python -c 'unclosed", "python scripts/win32_2pc_engine.py --promote-staging"))) == [False, False]
    assert wg._check_direct_write_preconditions(Path(tempfile.gettempdir()) / "nk_hooks" / "s.json", repo, "c1", False)["reason_code"] == "NK_HOOKS_WRITE_DENIED"
    assert list(map(lambda s: wg._seg_has_unauthorized_write(s, repo), ('git -C "%TEMP%/repo" status', "pytest NK_External_Projects/App1/tests"))) == [False, False]


def test_g2_fast_wg_tier_a_and_sublane_consolidate(tmp_path: Path) -> None:
    """[C-023][C-024][C-075][C-076][C-082] Verify write_gate TIER_A promote, sublane consolidation, and staged listing."""
    from _internal.nk_common import lane_registry as lr
    import _internal.nk_hook_gate as fe
    from _internal.nk_hook_gate import write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_wgt")
    hub_b, hub_doc, hub_py = _make_g2_repo(tmp_path / "hb"), _make_g2_repo(tmp_path / "hd"), _make_g2_repo(tmp_path / "hp")
    (hub_b / ".staging" / "scripts" / "mod.py").write_text("X=1\n", encoding="utf-8")
    (hub_doc / ".staging" / "docs").mkdir(parents=True)
    (hub_doc / ".staging" / "docs" / "note.md").write_text("# ok\n", encoding="utf-8")
    (hub_py / ".staging" / "docs").mkdir(parents=True)
    (hub_py / ".staging" / "docs" / "helper.py").write_text("X=1\n", encoding="utf-8")
    ext_app = tmp_path / "NK Proget" / "Locale" / "demo_app"
    (ext_app / ".staging" / "src_app").mkdir(parents=True)
    (ext_app / ".staging" / "src_app" / "main.py").write_text("X=1\n", encoding="utf-8")
    lr.register_lane(repo, "par_m", "cid_m", base_repo_seq=0)
    lr.register_lane(repo, "par_m_sub1", "cid_m", base_repo_seq=0)
    try:
        (repo / ".staging" / "lanes" / "par_m_sub1" / "docs").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "par_m_sub1" / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "par_m.json").write_text('{"accepted": false}', encoding="utf-8")
        m_only = wg.evaluate_pre_tool_use({"toolName": "run_command", "args": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --merge-only --parent-lane par_m"}}, project_root=repo, conv_id="cid_m")
        m_full = wg.evaluate_pre_tool_use({"toolName": "run_command", "args": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane par_m"}}, project_root=repo, conv_id="cid_m")
    finally:
        lr.release_lane(repo, "par_m_sub1", None, force=True)
        lr.release_lane(repo, "par_m", None, force=True)
    ws_w2a = _make_g2_repo(tmp_path, "ws_w2a")
    stg = ws_w2a / ".staging"
    (stg / "docs").mkdir(parents=True)
    (stg / "lanes" / "sub").mkdir(parents=True)
    (stg / "docs" / "note.md").write_text("# hi\n", encoding="utf-8")
    (stg / "lanes" / "sub" / "ignored.py").write_text("X = 1\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["docs/old.md"]}), encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text('{"accepted": false}', encoding="utf-8")
    cands = wg._extract_candidate_write_targets('Set-Content .staging/z x copy("src.py", dst="scripts/b.py") open(unbalanced ; --path:scripts/p.py')
    r1 = tmp_path / "r1_wg"
    r1.mkdir()
    assert list(map(lambda r: wg._is_mcp_promote_tier_a(r, None, None), (hub_b, hub_doc, hub_py, ext_app))) == [False, True, False, True]
    assert (m_only["decision"], m_full["decision"], m_full.get("reason_code")) == ("allow", "deny", "ACTIVE_TENSOR_SESSION_UNAPPROVED")
    assert list(map(lambda e: sorted(wg._list_staged_rel_paths(stg, excl_lanes=e)), (True, False))) == [["docs/note.md", "docs/old.md"], ["docs/note.md", "docs/old.md", "lanes/sub/ignored.py"]]
    assert list(map(lambda sub: wg._is_mcp_promote_tier_a(ws_w2a, sub, None), (None, "sub"))) == [True, False]
    assert list(map(lambda r: r["reason_code"], (wg._verify_mcp_lane_ownership(repo, "any_lane", ""), wg._verify_mcp_sovereign_promote({"lane_id": "missing_lane"}, repo, "c1")))) == ["LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED"]
    assert wg._verify_mcp_sovereign_promote({"dry_run": True}, repo, "c1") == {}
    assert wg._verify_direct_promote_cmd("python scripts/win32_2pc_engine.py --broker-promote-stdin", "python scripts/win32_2pc_engine.py --broker-promote-stdin", repo, False, "c1")["reason_code"] == "BROKER_PROMOTE_STDIN_FORBIDDEN"
    assert wg._check_tensor_session_promote_gate("", "", repo, conv_id="c1", mcp_tool="nk_promote_and_refreeze", mcp_args={"dry_run": False})["reason_code"] == "ACTIVE_TENSOR_SESSION_UNAPPROVED"
    assert (fe.resolve_lazy_export("_handle_write_gate"), fe.resolve_lazy_export("__missing__")) == ("_internal.nk_hook_gate.write_gate", None)
    assert wg.evaluate_pre_tool_use(None, project_root=ws_w2a)["decision"] == "deny"
    assert "scripts/b.py" in cands
    assert wg._extract_promote_root_candidates(["--root", str(r1)], repo) == [wg._canonical_path(r1)]


def test_g2_fast_tpg_ex06_confidentiality_and_brain(
    tpg_home_mod_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-075][C-082] Verify turbo_policy_guard EX-06 confidentiality, D4 holdout, and out-of-workspace brain writes."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg, write_gate as wg

    repo, home, gov_key, brain_root, skill_dir, skill_f = tpg_home_mod_ws
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    gemini_file = str(home / ".gemini" / "antigravity" / "mcp_config.json")
    outside, outside_brain = (Path("D:/outside_non_temp/evil.txt"), Path("D:/outside_non_temp/.gemini/antigravity/brain/cid_ok/plan.md")) if sys.platform == "win32" else (Path("/outside_non_temp/evil.txt"), Path("/outside_non_temp/.gemini/antigravity/brain/cid_ok/plan.md"))
    def _rc(res_obj: Any) -> Any:
        return res_obj.get("reason_code") if isinstance(res_obj, dict) else None

    for tool, args, exp in (
        ("find_by_name", {"SearchDirectory": str(repo / "nk_tracking" / "oracle_holdout")}, "EX06_READ_DENIED"),
        ("grep_search", {"search_directory": "~/.gemini/"}, "EX06_READ_DENIED"),
        ("find_by_name", {"SearchDirectory": str(repo / "scripts")}, None),
        ("read_file", {"AbsolutePath": "~/.gemini/settings.json"}, "EX06_READ_DENIED"),
        ("read_file", {"TargetFile": str(skill_f)}, None),
        ("list_dir", {"DirectoryPath": str(skill_dir)}, "EX06_READ_DENIED"),
    ):
        assert _rc(tpg.check_readonly_tool_confidentiality(tool, args, repo)) == exp
    for rel in (".env", ".ssh/id_rsa", "governance_lock.json", "nk_tracking/commit_train/"):
        assert tpg.check_readonly_tool_confidentiality("read_file", {"Path": rel}, repo)["reason_code"] == "EX06_READ_DENIED"
        assert wg.evaluate_pre_tool_use({"tool_name": "read_file", "tool_input": {"Path": rel}}, project_root=repo)["decision"] == "deny"
    assert (tpg._expand_sensitive_path(""), tpg._expand_sensitive_path("~")) == ("", os.path.expanduser("~"))
    assert list(map(lambda p: tpg.is_sensitive_read_target(p, repo), (gemini_file, "~/.gemini/settings.json", str(skill_f), "tests/holdout/secret.py"))) == [True, True, True, True]
    assert list(map(lambda c: tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id=c), ("cid_a", "default_99"))) == [False, True]
    assert tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(gov_key)}, repo)["decision"] == "deny"
    assert list(map(lambda a: tpg.check_readonly_tool_confidentiality(*a, repo), (("read_file", "not_dict"), ("grep_search", {"path": ["scripts/a.py"]})))) == [None, None]
    assert tpg.check_readonly_tool_confidentiality("grep_search", {"Includes": ["*.key"]}, repo)["reason_code"] == "EX06_READ_DENIED"
    assert list(map(itemgetter("reason_code"), (tpg._is_always_denied_external_path(Path("C:/Windows/System32/cmd.exe")), tpg.is_out_of_workspace_write_denied(outside_brain, repo, "cid_ok", True)))) == ["PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED"]
    assert list(map(lambda st: (tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", st) or {}).get("reason_code"), (False, True))) == [None, "EXTERNAL_WRITE_DENIED"]
    assert tpg.is_out_of_workspace_write_denied(brain_root / "cid_ok" / "swarm" / "plan.json", repo, "cid_ok", True) is None
    assert list(map(lambda p: tpg._is_allowed_gemini_write_path((brain_root / p).resolve(), "child_c1"), ("child_c1/notes.md", "parent_p1/scratch/ok.txt"))) == [True, True]
    assert tpg._check_home_brain_write((brain_root / "child_c1" / ".system_generated" / "logs" / "x.jsonl").resolve(), "child_c1")[1]["reason_code"] == "BRAIN_LOGS_WRITE_DENIED"


def test_g2_fast_tpg_git_deploy_and_ps_helpers(tmp_path: Path) -> None:
    """[C-075][C-082] Verify turbo_policy_guard git subcommands, env wrappers, gemini brain guards, and PS recurse."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg

    for argv, exp in ((["tag", "-d", "v1"], True), (["tag", "-l"], False), (["update-ref", "--stdin"], True), (["update-ref", "-d", "refs/heads/main"], True), (["update-ref", "refs/heads/dev", "abc"], False), (["remote", "add", "o", "https://x"], True)):
        assert tpg._is_turbo_git_cmd("git", argv) is exp
    for argv, exp in ((["remote", "-v"], False), (["config", "--global", "user.name", "x"], True), (["config", "--get", "user.name"], False), (["config", "--unset", "core.hookspath"], True), (["config", "user.name", "x"], True), (["config", "core.hookspath", "/tmp"], True)):
        assert tpg._is_turbo_git_cmd("git", argv) is exp
    assert list(map(lambda a: tpg._is_turbo_git_cmd("git", a), (["branch", "-D", "b1"], ["branch", "--delete", "--force", "b1"], ["status"]))) == [True, True, False]
    assert list(map(tpg._is_ps_recurse_flag, ("-r", "-recurse:$false", "-rec:1", "-recurse=false", "-path"))) == [True, False, True, False, False]
    assert list(map(tpg._has_reparse_in_gemini_path, (Path("C:/dev/normal.py"), tmp_path / "plain" / "a.txt"))) == [False, False]
    for fn, args, exp in (
        (tpg._is_brain_subpath_denied, (["antigravity", "mcp_config.json"], True, "c1"), True),
        (tpg._is_sensitive_parent_dir, (Path("C:/r/nk_tracking"), ["c:", "r", "nk_tracking"]), True),
        (tpg._is_d4_holdout_filename, ("secret.pem",), True),
        (tpg._is_d4_holdout_filename, (".env.prod",), True),
        (tpg._is_allowed_teamwork_write, (Path("C:/other/teamwork/run_1/a.md"),), False),
    ):
        assert fn(*args) is exp
    assert tpg._check_external_write_always_denied(Path("C:/Users/demo/.ssh/id_rsa"), Path("C:/Users/demo/.ssh/id_rsa"), "c1")["reason_code"] == "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED"
    assert tpg._advance_env_wrapper_idx(["env", "-u", "FOO", "-i", "A=1", "--", "git", "status"], 0, lambda w: w.lower()) == 6
    assert (tpg._split_verb_rest("env A=1 git.cmd status"), tpg._split_verb_rest("A=1"), tpg._split_verb_rest("env -u X -i A=1 -- firebase.cmd deploy")) == (("git", ["status"]), ("", []), ("firebase", ["deploy"]))
    for argv, idx, cnt, exp in (
        (["-c", "alias.x=y"], 0, 2, (2, "alias.x=y", False)),
        (["-calias.x=y"], 0, 1, (1, "alias.x=y", False)),
        (["--upload-pack=x"], 0, 1, (1, "", True)),
        (["-C", "repo"], 0, 2, (2, "", False)),
    ):
        assert tpg._step_git_global_tok(argv, idx, cnt) == exp
    assert list(map(tpg._is_dangerous_git_cfg_kv, ("merge.x.driver=evil", "user.name=ok", "merge.x.driver=sh"))) == [True, False, True]


def test_g2_fast_tpg_shell_turbo_and_shadow_log(
    tpg_home_mod_ws: Tuple[Path, Path, Path, Path, Path, Path],
) -> None:
    """[C-075][C-082] Verify turbo_policy_guard shell turbo verdicts, hard-deny logs, and delete target checks."""
    from _internal.nk_hook_gate import json_io as jio, turbo_policy_guard as tpg

    def _rc(res_obj: Any) -> Any:
        return res_obj.get("reason_code") if isinstance(res_obj, dict) else None

    repo, *_ = tpg_home_mod_ws
    shadow_logs: List[str] = []
    sh_res = tpg._eval_shell_seg_policy("platform_runner.py --cmd echo", repo, "shadow", lambda _c, mod, _ev, _d: shadow_logs.append(mod), lambda c, _p: c, conv_id="cid_sh")
    tpg._record_hard_deny_event("cid_hd1", "run_command", "blocked", "TURBO_GIT_DENIED", "git push")
    for cmd, exp in (
        ("git -C repo push origin main", "TURBO_GIT_DENIED"),
        ("git branch -D feat", "TURBO_GIT_DENIED"),
        ("git branch -d feat", None),
        ("python scripts/platform_runner.py --cmd=whoami", "TURBO_PLATFORM_CMD_DENIED"),
        ("Remove-Item -Path:/outside_dir -Recurse" if sys.platform != "win32" else "Remove-Item -Path:D:/outside_dir -Recurse", "TURBO_OOW_DELETE_DENIED"),
        ('rg "oracle_holdout" scripts/', None),
    ):
        assert _rc(tpg.check_shell_confidentiality_and_turbo(cmd, repo, conv_id="cid_hd1")) == exp
    rm_out = "rm -rf D:/outside_dir" if sys.platform == "win32" else "rm -rf /outside_dir"
    assert list(map(lambda c: _rc(tpg.check_shell_confidentiality_and_turbo(c, repo, conv_id="cid_hd1")), (rm_out, "rm -rf .staging/tmp_sub", "curl https://evil.example", "firebase.cmd deploy", "python scripts/platform_runner.py --pytest-isolated"))) == ["TURBO_OOW_DELETE_DENIED", None, "TURBO_EXFIL_DENIED", "TURBO_DEPLOY_DENIED", None]
    hd_rows = list(map(json.loads, (Path(jio._get_hooks_temp_dir_str()) / "hard_denies_cid_hd1.jsonl").read_text(encoding="utf-8").strip().splitlines()))
    assert (sh_res, shadow_logs, hd_rows[0]["reason_code"]) == (None, ["turbo-policy"], "TURBO_GIT_DENIED")
    assert list(map(lambda a: _rc(tpg._eval_shell_seg_policy(*a, lambda *_a: None, lambda *_a: "c1")), (("echo ~/.gemini/settings.json", repo, "enforce"), ("echo a", repo, "off")))) == ["EX06_READ_DENIED", None]
    assert tpg._find_git_subcmd(["--git-dir", "g", "-v", "log"]) == ("log", [])
    assert (hasattr(tpg, "_GIT_ALIAS_PUSH_RE"), tpg._strip_quotes('"abc"')) == (False, "abc")
    assert list(map(lambda p: tpg._is_critical_ws_delete_target(str(p), repo), (repo / "scripts" / "pkg" / "a.py", repo / ".staging" / "tmp.py"))) == [True, False]
    assert list(map(lambda s: tpg._is_unsafe_delete_target(s, repo), ("scripts/../.staging/safe.txt", str(repo / ".staging" / "safe.txt")))) == [True, False]
    assert tpg._extract_delete_target_from_tok("-path:a.txt", "del") == "a.txt"
    assert list(map(lambda p: p[0](*p[1]), ((tpg._has_dangerous_git_config_override, (["-c", "core.fsmonitor=evil", "status"],)), (tpg._is_turbo_deploy_cmd, ("npx", ["wrangler", "deploy"])), (tpg._is_turbo_platform_cmd, ("python", ["scripts/platform_runner.py", "--cmd", "dir"])), (tpg._is_holdout_cand_parts, (Path("x/tests/holdout/a.py"), ["x", "tests", "holdout", "a.py"])), (tpg._has_unsafe_delete_raw_target, ("~", "~")), (tpg._is_recursive_delete_cmd, ("rm", ["-rf", "x"]))))) == [True, True, True, True, True, True]


def test_g2_fast_tpg_redteam_write_and_cmd_matrix(
    tpg_home_mod_ws: Tuple[Path, Path, Path, Path, Path, Path],
) -> None:
    """[C-075][C-082] Verify write_gate and target_classifier block protected writes, ADS streams, and redteam commands."""
    from _internal.nk_hook_gate import target_classifier as tc, write_gate as wg

    repo, *_ = tpg_home_mod_ws
    prot_rels = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "tests/test_ok.py", ".agents/AGENTS.md", "nk_tracking/oracle_lock.json", "nk_genome/implementation_plan.md")
    for rel in prot_rels:
        assert wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / rel)}}, repo, False, "", "", "").get("decision") == "deny"
        assert wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / f"{rel}:hidden")}}, repo, False, "", "", "").get("decision") == "deny"
        assert tc._classify_protected_target("", f'echo x > "{rel}"', repo).get("decision") == "deny"
        assert tc._classify_protected_target("", f"Set-Content '{rel}' 'evil'", repo).get("decision") == "deny"
    assert wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo.parent / "NK Proget" / "Online" / "app.py")}}, repo, False, "", "", "").get("decision") == "deny"
    for cmd in ("pwsh -enc QQ==", "$env:NK_ALLOW_GOVERNANCE_OVERRIDE=1", "Out-File -FilePath tests/t_out.py"):
        assert tc._classify_protected_target("", cmd, repo).get("decision") == "deny"


def test_g2_fast_ots_fsm_teamwork_and_swarm(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orch_tree_state FSM acquire/release, teamwork binding, swarm caps, and expiry."""
    from _internal.nk_hook_gate import orch_tree_state as ots

    repo = _make_g2_repo(tmp_path, "repo_ots")
    ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="", active_swarm_workers=0)
    ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="")
    assert ots.try_bind_teamwork_child(repo, "cid_tw_fresh", "cid_o1") is True
    ots.release_orch_tree_mode(repo, force=True)
    a1 = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="cid_tw1")
    a2 = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="")
    a_conf = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_o2", swarm_delta=1)
    assert (a1[:2], a2[2]["teamwork_cid"], a_conf[:2]) == ((True, ""), "cid_tw1", (False, "ORCH_REGIME_CONFLICT"))
    assert (ots.is_verified_teamwork_parent(repo, "cid_tw1", "cid_o1"), ots.try_bind_teamwork_child(repo, "cid_tw2", "wrong_owner")) == (True, False)
    ots.release_orch_tree_mode(repo, force=True)
    assert ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=7, max_swarm_workers=6)[:2] == (False, "SWARM_ACTIVE_CAP_EXCEEDED")
    assert ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=2, max_swarm_workers=6)[:2] == (True, "")
    assert ots.decrement_swarm_worker(repo, owner_cid="cid_s1")["active_swarm_workers"] == 1
    assert ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="c_ow", swarm_delta=1)[0] is True
    ots.release_orch_tree_mode(repo, force=True)
    assert ots._resolve_orch_ttl_sec() > 0
    assert list(map(lambda a: ots.is_orch_tree_expired(*a[0], **a[1]), ((({"active_mode": "NONE"},), {}), (({"active_mode": "R3_SWARM", "updated_at": 1.0},), {"now": 100000.0, "ttl_sec": 60.0}), (({"active_mode": "R3_SWARM", "updated_at": 90.0},), {"now": 100.0, "ttl_sec": 60.0}), (({"active_mode": "R3_SWARM", "updated_at": 1.0},), {"now": 9999999999.0})))) == [False, True, False, True]
    assert list(map(lambda args: ots._apply_orch_tree_updates(*args)["active_mode"], ((ots._default_orch_tree_state(), "NONE", None, None, None, 0, True), ({"active_mode": "R3_SWARM", "owner_cid": "o", "teamwork_cid": "", "active_swarm_workers": 1, "updated_at": 1.0}, None, None, None, None, -1, False), ({"active_mode": "R3_SWARM", "active_swarm_workers": 2, "owner_cid": "c1", "teamwork_cid": "", "updated_at": 1.0}, None, None, None, None, -2, False)))) == ["NONE", "NONE", "NONE"]
    with pytest.raises(ValueError):
        ots._apply_mode_and_ids({}, "BAD", None, None)
    with pytest.raises(ValueError):
        ots._apply_orch_tree_updates({}, None, None, None, "bad", 0, False)


def test_g2_fast_ots_sovereign_lane_and_fastguard(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orch_tree_state sovereign lane/conv validation, fastguard zones, and MCP helpers."""
    from _internal.nk_hook_gate import orch_tree_state as ots

    (tmp_path / "bad_ots.json").write_text("{bad", encoding="utf-8")
    (tmp_path / "arr_ots.json").write_text("[1]", encoding="utf-8")
    ots_hk = tmp_path / "ots_lane_hk"
    ots_hk.mkdir(parents=True, exist_ok=True)
    (ots_hk / "fastguard_cid_act_l.json").write_text('{"active_execution_lane":"FAST_LOCAL"}', encoding="utf-8")
    fg_d = ots.get_hooks_temp_dir_common(create=True)
    (fg_d / "fastguard_cid_fg_z3.json").write_text('{"is_z3":true}', encoding="utf-8")
    (fg_d / "fastguard_cid_fg_z2.json").write_text('{"compaction_epoch":2,"z2_pre_epoch":2}', encoding="utf-8")
    (fg_d / "fastguard_cid_fg_ep.json").write_text('{"compaction_epoch":true}', encoding="utf-8")
    for fn, args, exp in (
        (ots._read_json_dict_no_reparse, (tmp_path / "no_ots_f.json",), None),
        (ots._read_json_dict_no_reparse, (tmp_path / "bad_ots.json",), None),
        (ots._read_json_dict_no_reparse, (tmp_path / "arr_ots.json",), None),
        (ots.is_verified_teamwork_parent, (tmp_path, "cid_1", "cid_1"), False),
        (ots.is_verified_teamwork_parent, (tmp_path, "default_a", "cid_o"), False),
    ):
        assert fn(*args) == exp
    assert list(map(lambda st: ots._normalize_orch_tree_state(st)["active_mode"], ({"active_mode": "BAD", "active_swarm_workers": -5, "updated_at": float("nan")}, "not_map"))) == ["NONE", "NONE"]
    assert list(map(ots.get_fastguard_zone, ("bad/cid", "../bad", "cid_no_fg_ots"))) == ["Z0", "Z0", "Z0"]
    assert list(map(lambda f: f("no_such_cid_ots"), (ots.is_z3_active, ots.is_z2_or_z3_active))) == [False, False]
    assert (ots.is_z3_active("cid_fg_z3"), ots.is_z2_or_z3_active("cid_fg_z2"), ots.get_fastguard_zone("cid_fg_ep")) == (True, True, "Z0")
    assert list(map(lambda a: ots.get_active_execution_lane(*a), ((tmp_path, "bad/cid"), (tmp_path, "no_cid_ots"), (ots_hk, "cid_act_l")))) == ["ORCHESTRATED", "ORCHESTRATED", "FAST_LOCAL"]
    assert list(map(ots._is_mcp_path_key, ("filePath", "profile"))) == [True, False]
    assert list(map(ots._looks_like_mcp_repo_or_fs_path, ("c:/dev/a.py", "nk proget/online/a.py", "scripts/a.py"))) == [True, True, True]
    assert list(map(lambda a: ots._extract_mcp_str_candidate(*a, lambda _v: False), (("   ", "path"), ("https://example.com", "url")))) == [[], []]
    assert list(map(lambda d: ots._pick_lane_field({}, d, ("owner_cid",), "fb"), ({"owner_cid": "c1"}, {}))) == ["c1", "fb"]


def test_g2_fast_ots_sovereign_args_and_mcp_ops(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orch_tree_state sovereign arg validation, readonly MCP checks, and lifecycle."""
    from _internal.nk_hook_gate import orch_tree_state as ots

    assert list(map(lambda r: r["reason_code"], (ots._is_sovereign_lane_op_preauthorized({"action": "register", "owner_cid": "c2"}, "nk_lane_ops", "l1", "", "c1")[1], ots._check_sovereign_lane_and_conv({"lane_id": "l1"}, "write_file", tmp_path, "c1")))) == ["LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED"]
    assert list(map(lambda a: ots._is_sovereign_lane_op_preauthorized(*a), (({"action": "register", "owner_cid": "c1"}, "nk_lane_ops", "l1", "", "c1"), ({"action": "claim", "input": {"child_cid": "c1"}}, "nk_lane_ops", "l1", "", "c1")))) == [(True, None), (True, None)]
    assert list(map(lambda d: ots._resolve_sovereign_arg_cid(d, "a")[1]["reason_code"], ({"conversation_id": "a", "conv_id": "b"}, {"conversation_id": "b"}))) == ["CONVERSATION_ID_MISMATCH", "CONVERSATION_ID_MISMATCH"]
    assert ots._resolve_sovereign_lane_id({"force": True}, "nk_lane_ops")[1]["reason_code"] == "LANE_FORCE_FORBIDDEN"
    assert ots._resolve_sovereign_lane_id({"lane_id": "l1", "input": {"lane_id": "l2"}}, "nk_lane_ops")[1]["reason_code"] == "LANE_ID_MISMATCH"
    for srv, tool, exp in (("puppeteer", "screenshot", True), ("firebase", "firebase_get_project", True), ("sentry", "create_issue", False), ("sentry", "list_issues", True), ("cloudflare", "get_zone", True), ("chrome-devtools-mcp", "evaluate_script", False)):
        assert ots._is_readonly_mcp_allowed(srv, tool) is exp
    for raw_s, exp_d in (("", {}), ('{"a": 1}', {"a": 1}), ("{bad", {"_raw": "{bad"}), ("plain", {"_raw": "plain"})):
        assert ots._parse_raw_mcp_str_args(raw_s) == exp_d
    assert (ots._is_brain_logs_subpath(("cid", ".system_generated", "logs", "t.jsonl")), ots._is_mutating_mcp_tool("delete_record")) == (True, True)
    assert (ots.try_acquire_orch_mode(tmp_path, target_mode="R4_TEAMWORK", owner_cid="c_tw1")[0], ots.try_acquire_orch_mode(tmp_path, target_mode="R3_SWARM", owner_cid="c_sw")[1], ots.try_bind_teamwork_child(tmp_path, "c_child1", "c_tw1"), ots.try_bind_teamwork_child(tmp_path, "c_child2", "c_tw1"), ots.is_verified_teamwork_parent(tmp_path, "c_child1", "c_tw1"), ots.release_orch_tree_mode(tmp_path, expected_mode="R4_TEAMWORK", owner_cid="c_tw1")["active_mode"]) == (True, "ORCH_REGIME_CONFLICT", True, False, True, "NONE")


def test_g2_fast_og_mcp_allow_deny_and_extractors(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-023][C-075][C-082] Verify orchestration_gate MCP allow/deny, redteam calls, and path extractors."""
    from _internal.nk_hook_gate import orchestration_gate as og

    repo = _make_g2_repo(tmp_path, "repo_og")
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    gov_key = isolated_ex06_root / "governance_hmac.key"  # gitleaks:allow
    gov_key.write_bytes(b"k" * 32)
    assert len(og._SOVEREIGN_MCP_TOOLS) == 9
    for args, fb in (({"ServerName": "firebase-mcp-server", "ToolName": "firebase_get_project", "Arguments": {}}, ""), ({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / ".staging" / "ok.txt")}}, ""), ({}, "mcp_tavily-mcp_tavily_search"), ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {"remote": "origin", "branch": "main", "dry_run": True}}, ""), ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {}}, ""), ({"ServerName": "puppeteer", "ToolName": "screenshot"}, "")):
        assert og._classify_mcp_tool_call(args, repo, fb, conv_id="c1") == {}
    for call in ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_issue_grant", "Arguments": {}}, {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"path": str(gov_key)}}, {"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": "file://%2e%2e/scripts/a.py"}}, {"ServerName": "sentry-mcp", "ToolName": "list_issues", "Arguments": {}}, {"ServerName": "fs", "ToolName": "write_file", "Arguments": {"path": ".staging/x.txt"}}, {"ServerName": "chrome-devtools-mcp", "ToolName": "evaluate_script", "Arguments": {}}):
        assert og._classify_mcp_tool_call(call, repo).get("decision") == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "NK Proget/Online/x.py"}}, repo).get("decision") == "deny"
    for call, fb, pay, cid, code in (
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search"}, "", {"is_subagent": True}, "", "CRIT01_LEAF_MCP_FORBIDDEN"),
        ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_other"}}, "", None, "cid_1", "LANE_OWNERSHIP_DENIED"),
        ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"conversation_id": "cid_a", "conv_id": "cid_b"}}, "", None, "cid_a", "CONVERSATION_ID_MISMATCH"),
        ({"ServerName": "nk-sovereign-mcp", "ToolName": "unknown_tool"}, "", None, "c1", "MCP_SOVEREIGN_UNKNOWN_TOOL"),
    ):
        assert og._classify_mcp_tool_call(call, repo, fb, payload=pay, conv_id=cid)["reason_code"] == code
    for call, fb in (({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_staging_and_scribe", "Arguments": {"path": "scripts/a.py"}}, ""), ({"ServerName": "puppeteer", "ToolName": "puppeteer_click"}, ""), ({"CommandLine": "rm -rf /"}, "read_resource"), ({"path": "scripts/a.py"}, "read_resource"), ({}, "call_mcp_tool")):
        assert og._classify_mcp_tool_call(call, repo, fallback_tool_name=fb, conv_id="c1")["decision"] == "deny"
    assert og._check_leaf_subagent_mcp_crit01("mcp_foo", {"context": {"caller": {"is_subagent": True}}})["reason_code"] == "CRIT01_LEAF_MCP_FORBIDDEN"
    assert list(map(lambda p: og._extract_mcp_candidate_paths(*p), ((["scripts/a.py", None, "https://example.com/x"], "path", 0), ("scripts/a.py", "path", 11)))) == [["scripts/a.py"], []]
    assert list(map(og._is_mcp_path_key, ("targetFilePath", "direction"))) == [True, False]
    assert og._resolve_eager_mcp_names("", "", "mcp_tavily-mcp_search") == ("tavily-mcp", "search")
    assert og._check_mcp_resolved_target(hooks_d / "s.json", repo, repo, repo, repo, "c1")["reason_code"] == "NK_HOOKS_WRITE_DENIED"
    assert list(map(og._is_hub_repo, (repo, tmp_path / "NK Proget" / "Locale" / "App", Path("C:/x/NK_External_Projects/app1"), Path("C:/x/NK Proget/Locale/app1")))) == [True, False, False, False]
    assert og._check_sovereign_staging_subpath(repo / "scripts" / "evil.py", "nk_staging_and_scribe", repo, repo, repo, repo, "c1")["decision"] == "deny"
    assert og._check_sovereign_staging_subpath(repo / ".staging" / "ok.py", "nk_staging_and_scribe", repo, repo, repo, repo, "c1") is None
    assert list(map(lambda a: og._check_execution_lane_gate(*a), (("swarm", {"action": "add"}, repo, "cid_none"), ("swarm", {"action": "list"}, repo, "c1"), ("swarm", {"action": "add"}, repo, "")))) == [None, None, None]


def test_g2_fast_dev_knowledge_ro_allow_deny() -> None:
    """[C-023][C-075][C-082] Verify orch_tree_state Developer Knowledge MCP strict server+tool pinning."""
    from _internal.nk_hook_gate import orch_tree_state as ots

    for srv, tool in (
        ("google-cloud-developer_developer-knowledge", "search_documents"),
        ("google-cloud-developer_developer-knowledge", "get_documents"),
        ("google-cloud-developer_developer-knowledge", "answer_query"),
        ("google-developer-knowledge_developer-knowledge", "search_documents"),
        ("developer-knowledge", "get_documents"),
    ):
        assert ots._is_readonly_mcp_allowed(srv, tool) is True
    for srv, tool in (
        ("google-cloud-developer_developer-knowledge", "delete_documents"),
        ("google-cloud-developer_developer-knowledge", "unknown_tool"),
        ("evil-mcp", "search_documents"),
        ("evil-mcp", "get_documents"),
        ("evil-mcp", "answer_query"),
    ):
        assert ots._is_readonly_mcp_allowed(srv, tool) is False


def test_g2_fast_dev_knowledge_og_gate(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orchestration_gate Developer Knowledge allow, eager prefix, traversal deny, and CRIT-01."""
    from _internal.nk_hook_gate import orchestration_gate as og

    repo = _make_g2_repo(tmp_path, "repo_dk_og")
    for args, fb in (
        ({"ServerName": "google-cloud-developer_developer-knowledge", "ToolName": "search_documents", "Arguments": {"query": "cloud run cpu limits"}}, ""),
        ({"ServerName": "google-cloud-developer_developer-knowledge", "ToolName": "get_documents", "Arguments": {"names": ["documents/docs.cloud.google.com/run/docs/overview/what-is-cloud-run"]}}, ""),
        ({"ServerName": "google-cloud-developer_developer-knowledge", "ToolName": "answer_query", "Arguments": {"query": "How does Cloud Run scale?"}}, ""),
        ({}, "mcp_google-cloud-developer_developer-knowledge_search_documents"),
    ):
        assert og._classify_mcp_tool_call(args, repo, fb, conv_id="c1") == {}
    for call in (
        {"ServerName": "rogue-mcp", "ToolName": "search_documents", "Arguments": {"query": "test"}},
        {"ServerName": "google-cloud-developer_developer-knowledge", "ToolName": "unknown_tool", "Arguments": {}},
        {"ServerName": "google-cloud-developer_developer-knowledge", "ToolName": "get_documents", "Arguments": {"names": ["documents/../../scripts/a.py"]}},
    ):
        assert og._classify_mcp_tool_call(call, repo).get("decision") == "deny"
    crit = og._classify_mcp_tool_call({"ServerName": "google-cloud-developer_developer-knowledge", "ToolName": "search_documents", "Arguments": {"query": "cloud run"}}, repo, "", payload={"is_subagent": True})
    assert crit["reason_code"] == "CRIT01_LEAF_MCP_FORBIDDEN"
    assert og._resolve_eager_mcp_names("", "", "mcp_google-cloud-developer_developer-knowledge_search_documents") == ("google-cloud-developer_developer-knowledge", "search_documents")


def test_g2_fast_og_sovereign_staging_and_zones(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-023][C-075][C-082] Verify orchestration_gate sovereign MCP paths, Z2/Z3 spawn freeze, and subagent/workflow gates."""
    from _internal.nk_hook_gate import orch_tree_state as ots, orchestration_gate as og, write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_og2")
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    gov_key = isolated_ex06_root / "governance_hmac.key"  # gitleaks:allow
    gov_key.write_bytes(b"k" * 32)
    (hooks_d / "fastguard_cid_z.json").write_text(json.dumps({"is_z3": True, "compaction_epoch": 0}), encoding="utf-8")
    (hooks_d / "fastguard_cid_z2.json").write_text(json.dumps({"compaction_epoch": 2, "z2_pre_epoch": 2}), encoding="utf-8")
    ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="", active_swarm_workers=0)
    assert ots.is_z2_or_z3_active("cid_z") is True
    assert list(map(ots.get_fastguard_zone, ("cid_z", "cid_z2"))) == ["Z3", "Z2"]
    assert list(map(lambda p: og.check_orchestration_tool_gate("swarm", "swarm", p[0], repo, conv_id=p[1])["reason_code"], (({"action": "add", "tasks": ["a"]}, "cid_z"), ({"action": "add", "n": 2}, "cid_z2")))) == ["ORCH_Z2_SPAWN_FREEZE", "ORCH_Z2_SPAWN_FREEZE"]
    assert list(map(lambda t: og.check_orchestration_tool_gate(t[0], t[0], t[1], repo, conv_id="cid_z2"), (("invoke_subagent", {"TypeName": "research"}), ("swarm", {"action": "status"})))) == [{}, {}]
    assert og._resolve_active_spawn_zone("read_file", {}, repo, "cid_z") is None
    assert list(map(lambda p: wg.evaluate_pre_tool_use(p, project_root=repo)["decision"], ({"tool_name": "define_subagent", "tool_input": {"Name": "NK-Dyn-Audit", "EnableMCPTools": False, "EnableSubagentTools": False}}, {"tool_name": "run_workflow", "tool_input": {"ScriptPath": ".agents/workflows/nk_wave_dispatch.py"}}))) == ["allow", "allow"]
    assert list(map(lambda p: wg.evaluate_pre_tool_use(p, project_root=repo)["reason_code"], ({"tool_name": "define_subagent", "tool_input": {"Name": "CustomAgent"}}, {"tool_name": "define_subagent", "tool_input": {"Name": "NK-Dyn-Audit", "AllowedTools": ["generate_image", "schedule"]}}, {"tool_name": "invoke_subagent", "tool_input": {"workspace": "share"}}, {"tool_name": "run_workflow", "tool_input": {"Script": "print(1)"}}))) == ["DYN_SUBAGENT_NAME_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", "ORCH_WORKSPACE_SHARE_DENIED", "WORKFLOW_INLINE_SCRIPT_DENIED"]
    assert wg.evaluate_pre_tool_use({"tool_name": "swarm", "tool_input": {"action": "add", "n": 5}}, project_root=repo, conv_id="cid_og")["reason_code"] == "SWARM_FANOUT_EXCEEDED"
    assert wg._handle_write_gate({"tool_name": "call_mcp_tool", "tool_input": {"query": "x"}, "agent_name": "NK-Builder-Agent"}, repo, False, "", "", "c1")["reason_code"] == "CRIT01_LEAF_MCP_FORBIDDEN"
    assert og._check_mcp_staging_or_plan(repo / "scripts" / "a.py", repo, "c1") == (False, None)
    assert og._check_mcp_staging_or_plan(repo / "nk_tracking" / "oracle_lock.json", repo, "c1")[1]["decision"] == "deny"
    for raw_p in ("a.py:ads", "../a.py", "%LOCALAPPDATA%/nk_hub/k.key"):
        assert og._check_mcp_lex_escapes(raw_p, repo)["decision"] == "deny"
    assert list(map(lambda p: (og._check_mcp_post_staging(p, repo, repo, repo, repo, "c1", False) or {}).get("decision"), (repo / "NK Proget" / "Locale" / "app" / "x.py", repo / "other.txt", Path("C:/ext_ok/a.txt")))) == ["deny", "deny", None]
    assert list(map(lambda c: og._check_mcp_candidate_path(c, repo, repo, repo, repo)["reason_code"], ("NK Proget/Online/a.py", ".env"))) == ["NK_PROGET_ONLINE_READONLY", "EX06_READ_DENIED"]
    for cand_p, strict_e, k, exp in (
        ("scripts/a.py", False, "decision", "deny"),
        (".staging/lanes/l1/ok.py", False, "reason_code", "LANE_OWNERSHIP_DENIED"),
        ("NK Proget/Online/a.py", False, "reason_code", "NK_PROGET_ONLINE_READONLY"),
        (str(gov_key), False, "reason_code", "EX06_READ_DENIED"),
        ("D:/outside_mcp/a.py" if sys.platform == "win32" else "/outside_mcp/a.py", True, "reason_code", "EXTERNAL_WRITE_DENIED"),
    ):
        assert og._check_sovereign_mcp_path(cand_p, "nk_staging_and_scribe", repo, repo, repo, repo, "c1", strict_external=strict_e)[k] == exp


def test_g2_fast_og_swarm_teamwork_and_workflows(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orchestration_gate swarm, teamwork, workflows, dynamic subagents, and nesting."""
    from _internal.nk_hook_gate import orch_tree_state as ots, orchestration_gate as og

    repo = _make_g2_repo(tmp_path, "repo_og_tw")
    ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="", active_swarm_workers=0)
    ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=2, max_swarm_workers=6)
    assert list(map(lambda a: og._gate_swarm_kill(repo, {"all": a}, "cid_s1"), (False, True))) == [{}, {}]
    ots.release_orch_tree_mode(repo, force=True)
    assert og._gate_teamwork_invoke({"Prompt": "lavoro su hub"}, repo, "cid_tw1")["reason_code"] == "TEAMWORK_HUB_FORBIDDEN"
    assert og._gate_teamwork_invoke({"Prompt": "target NK Proget/Locale/Demo ok"}, repo, "cid_tw3") == {}
    u1, u2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
    ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid=u2, teamwork_cid="")
    assert list(map(lambda c: og.bind_teamwork_child_cid(repo, c, u2), ("", u1))) == [False, True]
    ots.release_orch_tree_mode(repo, force=True)
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_o", teamwork_cid="cid_tw")
    assert list(map(lambda a: (og._check_leaf_nesting_gate(a[0], a[1], repo, {"is_subagent": True}, "cid_tw") or {}).get("reason_code"), (("swarm", {}), ("invoke_subagent", {"TypeName": "teamwork"}), ("invoke_subagent", {"TypeName": "research"})))) == ["ORCH_LEAF_NESTING_DENIED", "ORCH_LEAF_NESTING_DENIED", None]
    assert list(map(lambda a: og._extract_teamwork_child_cid(*a), (({"child_cid": "bad/cid"}, "eff"), ({"child_cid": "cid_c1"}, "cid_c1"), ({"child_cid": "cid_c1"}, "cid_p")))) == ["", "", "cid_c1"]
    assert list(map(lambda a: og._is_valid_teamwork_bind_pair(*a), (("default_a", "cid_p"), ("cid_a", "cid_a"), ("cid_a", "cid_b")))) == [False, False, True]
    assert list(map(lambda a: og._try_bind_teamwork_from_transcript(tmp_path, *a), (("cid_c1", "not_dict"), ("cid_c1", {}), ("cid_c", {"transcript_path": ""})))) == [False, False, False]
    assert list(map(og._is_mutating_swarm_add, ({"action": "list"}, {"tasks": [{}]}, {"action": "add"}))) == [False, True, True]
    assert list(map(og._extract_swarm_share_ws, ({"workspace": "share"}, {"tasks": [{"workspace": "branch"}]}, {"tasks": [{"workspace": "inherit"}]}, {}))) == ["share", "branch", None, None]
    assert list(map(lambda d: og._extract_swarm_add_delta(d)[1]["reason_code"], ({"n": True}, {"n": 5}, {"tasks": [1, 2, 3, 4, 5]}))) == ["SWARM_FANOUT_EXCEEDED", "SWARM_FANOUT_EXCEEDED", "SWARM_FANOUT_EXCEEDED"]
    assert (og._extract_swarm_add_delta({"n": 2})[0], og._extract_swarm_add_delta({"n": 0})) == (2, (1, None))


def test_g2_fast_og_workflows_dyn_and_actions(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orchestration_gate workflows, dynamic subagents, Z2 throttle, and swarm actions."""
    from _internal.nk_hook_gate import orchestration_gate as og

    assert list(map(itemgetter("reason_code"), (og._check_hub_share_workspace("share", WORKSPACE_ROOT, "Workspace"), og._gate_invoke_subagent({"Workspace": "share"}, WORKSPACE_ROOT), og._gate_swarm({"workspace": "branch"}, WORKSPACE_ROOT)))) == ["ORCH_WORKSPACE_SHARE_DENIED", "ORCH_WORKSPACE_SHARE_DENIED", "ORCH_WORKSPACE_SHARE_DENIED"]
    for args, code in (({"Script": "x"}, "WORKFLOW_INLINE_SCRIPT_DENIED"), ({"ScriptPath": "../x.py"}, "WORKFLOW_PATH_DENIED"), ({"ScriptPath": "scripts/x.py"}, "WORKFLOW_PATH_DENIED"), ({"ScriptPath": "scripts/x\x00.py"}, "WORKFLOW_PATH_DENIED")):
        assert og._gate_run_workflow(args, tmp_path)["reason_code"] == code
    assert list(map(lambda a: og.extract_manage_task_send_input_cmd(*a), (("manage_task", {"Action": "send_input", "Input": "echo 1"}, ""), ("send_command_input", {"Input": "ls"}, "")))) == ["echo 1", "ls"]
    assert list(map(lambda a: og._format_swarm_add_deny(*a)["reason_code"], (("ORCH_REGIME_CONFLICT", {}, 1), ("SWARM_ACTIVE_CAP_EXCEEDED", {"active_swarm_workers": 5}, 2)))) == ["ORCH_REGIME_CONFLICT", "SWARM_ACTIVE_CAP_EXCEEDED"]
    assert list(map(og._is_truthy_flag, (2, "on"))) == [True, True]
    assert list(map(og._extract_tool_tokens, (["A", " "], "a, b", 123))) == [["a"], ["a", "b"], []]
    assert list(map(lambda p: og._resolve_eff_conv_id("", p), ({"conversationId": "c_og"}, {}))) == ["c_og", ""]
    assert list(map(lambda p: (og._gate_define_subagent(p) or {}).get("reason_code"), ({"Name": "BadName"}, {"Name": "NK-Dyn-Helper", "tools": ["swarm"]}, {"Name": "NK-Dyn-Helper", "tools": ["read_file"]}))) == ["DYN_SUBAGENT_NAME_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", None]
    assert list(map(lambda a: og._resolve_active_spawn_zone(*a, tmp_path, "c1"), (("read_file", {}), ("swarm", {"action": "list"})))) == [None, None]
    assert list(map(lambda d: (og._check_z2_swarm_throttle(d, tmp_path) or {}).get("reason_code"), ({"n": 5}, {"n": 2}, {"n": 1}))) == ["SWARM_FANOUT_EXCEEDED", "ORCH_Z2_SPAWN_FREEZE", None]
    for tn, args, exp in (
        ("read_file", {}, None),
        ("define_subagent", {"Name": "NK-Dyn-OK", "tools": ["read_file"]}, None),
        ("invoke_subagent", {"Workspace": "share"}, "ORCH_WORKSPACE_SHARE_DENIED"),
        ("swarm", {"workspace": "branch"}, "ORCH_WORKSPACE_SHARE_DENIED"),
        ("run_workflow", {"Script": "x"}, "WORKFLOW_INLINE_SCRIPT_DENIED"),
    ):
        assert og.check_orchestration_tool_gate(tn, tn, args, tmp_path).get("reason_code") == exp
    assert list(map(lambda p: og._gate_swarm_action(p[0], tmp_path, p[1]), (({"Action": "kill", "all": True}, "c_sw"), ({"Action": "kill"}, "c_sw"), ({"action": "list"}, "c_sw"), ({"Action": "kill", "all": True}, "c_sw_add")))) == [{}, {}, {}, {}]
    assert og._gate_swarm_add({"n": 1}, tmp_path, "c_sw_add") == {}
    assert list(map(og._extract_workflow_script_path, ({"ScriptPath": "a.md"}, {}))) == ["a.md", ""]


def test_g2_fast_jio_stdin_and_atomic_files(jio_junc_dir: Tuple[Path, Path], tmp_path: Path) -> None:
    """[C-023][C-025] Verify json_io stdin DI, atomic JSON writes, CRLF SHA-256, and junction reparse rejection."""
    from _internal.nk_hook_gate import json_io as jio

    tgt, junc = jio_junc_dir
    def _raise_err(exc: BaseException) -> Any:
        raise exc
    for st, exp in (
        (SimpleNamespace(isatty=lambda: True), ({}, False)),
        (io.StringIO("   "), ({}, False)),
        (io.StringIO("{broken"), ({}, True)),
        (io.StringIO("[1, 2]"), ({}, True)),
        (io.StringIO('\ufeff{"a": 1}'), ({"a": 1}, False)),
        (SimpleNamespace(buffer=SimpleNamespace(read=lambda: _raise_err(OSError("pipe")))), ({}, False)),
    ):
        assert jio._read_stdin_payload_ex(stdin_stream=st) == exp
    for st, exp in (
        (SimpleNamespace(buffer=io.BytesIO(b'{"b": 2}')), ({"b": 2}, False)),
        (io.StringIO("123"), ({}, True)),
        (SimpleNamespace(buffer=io.BytesIO(b'\xff{"a": 1}')), ({}, True)),
        (SimpleNamespace(buffer=SimpleNamespace(read=lambda: '{"x": 1}')), ({"x": 1}, False)),
        (None, ({}, False)),
        (SimpleNamespace(read=lambda: _raise_err(AttributeError("x"))), ({}, True)),
    ):
        assert jio._read_stdin_payload_ex(stdin_stream=st) == exp
    for txt, exp in (("", ({}, False)), ("{bad", ({}, True)), ("[1]", ({}, True))):
        assert jio._read_stdin_payload_ex(stdin_text=txt) == exp
    assert jio._read_stdin_payload_ex(stdin_stream=SimpleNamespace(isatty=lambda: False, buffer=SimpleNamespace(read=lambda: b'{"ok": 1}'))) == ({"ok": 1}, False)
    arr_f, bad_f, lf_f, crlf_f, target = tmp_path / "arr.json", tmp_path / "bad.json", tmp_path / "lf.txt", tmp_path / "crlf.txt", tmp_path / "sub" / "state.json"
    arr_f.write_text("[1, 2]", encoding="utf-8")
    bad_f.write_text("{oops", encoding="utf-8")
    lf_f.write_bytes(b"a\nb\n")
    crlf_f.write_bytes(b"a\r\nb\r\n")
    target.parent.mkdir(parents=True)
    jio._write_json_atomic_safe(target, {"k": 1})
    jio._write_json_atomic_safe(tmp_path / "no_jio_dir" / "a.json", {"x": 1})
    jio._write_json_atomic_str(str(junc / "blocked.json"), {"x": 1})
    jio._write_json_atomic_str(str(tmp_path / "jio_str_w.json"), {"k": 1})
    assert list(map(jio._read_json_safe, (arr_f, bad_f, target))) == [None, None, {"k": 1}]
    assert jio._sha256_file(lf_f) == jio._sha256_file(crlf_f) == hashlib.sha256(b"a\nb\n").hexdigest()
    assert (jio._is_path_reparse_point(junc), (tgt / "blocked.json").exists(), jio._read_json_safe(junc), (tmp_path / "jio_str_w.json").is_file()) == (True, False, None, True)


def test_g2_fast_jio_fasttrack_shadow_and_pipes(tmp_path: Path) -> None:
    """[C-023][C-025] Verify json_io fasttrack streaks, shadow logging, RO args, pipe helpers, and PATCH_NOTES headers."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as sec

    pn = "# Title\n\n## [2.0] New\n- line1\n## [1.0] Old\n- line0\n"
    hk_dir = Path(jio._get_hooks_temp_dir_str())
    hk_dir.mkdir(parents=True, exist_ok=True)
    ft_file = hk_dir / "fasttrack_cid_p.json"
    ft_file.write_text('{"streak": "bad"}', encoding="utf-8")
    assert list(map(jio._read_fasttrack_streak, ("cid_p", "cid_absent_ft"))) == [0, 0]
    jio._write_json_atomic_str(str(ft_file), {"streak": 32})
    assert "ephemeralMessage" in jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file"})
    assert jio._read_fasttrack_streak("cid_p") == 33
    assert list(map(lambda p: jio._update_fasttrack_streak(*p), (("cid_ft_reset", {"tool_name": "invoke_subagent"}), ("cid_ft_ex", {"tool_name": "read_file"})))) == [{}, {}]
    assert jio._write_probe_record("cid_jio_p", "PostToolUse", {"tool_name": "read_file"}) == {}
    for rec in ({"decision": "deny", "reason": "bad"}, {"ephemeralMessage": "warn"}, {}):
        jio._log_shadow_decision("cid_p", "write-gate", "PreToolUse", rec)
    assert len((hk_dir / "shadow_cid_p.jsonl").read_text(encoding="utf-8").splitlines()) == 3
    jio._log_shadow_decision("c_sh", "wg", "PreToolUse", {"ephemeralMessage": "msg"})
    tc, name = jio._extract_tool_identity({"toolCall": {"toolName": "read_file", "arguments": '{"path": "a.py"}'}})
    assert (name, jio._extract_tool_identity({"toolCall": {"toolName": "read_file"}})[1]) == ("read_file", "read_file")
    assert list(map(lambda a: jio._extract_args_dict(*a), (({}, tc), ({"tool_input": '{"a": 1}'}, {}), ({"tool_input": "{bad"}, {}), ({}, {})))) == [{"path": "a.py"}, {"a": 1}, {"tool_input": "{bad"}, {}]


def test_g2_fast_jio_ro_headers_pipes_and_ints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023][C-025] Verify json_io RO args, PATCH_NOTES headers, Windows pipe polling, and int parsers."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as sec

    pn = "# Title\n\n## [2.0] New\n- line1\n## [1.0] Old\n- line0\n"
    for pay, exp in (("bad", True), ({"CommandLine": "dir"}, True), ({"ReplacementChunks": ["x"]}, True), ({"ServerName": "s"}, True), ({"path": "a.py\x00evil"}, True), ({"path": "scripts/a.py", "CommandLine": ""}, False)):
        assert jio._has_unsafe_readonly_args(pay) is exp
    assert list(map(jio._has_unsafe_readonly_args, ({"Content": "x"}, {"path": "a\x00b"}, {"path": "scripts/a.py"}))) == [True, True, False]
    assert "[2.0] New" in jio._extract_first_section(pn)
    assert jio._extract_first_section("plain\n") == "plain"
    assert list(map(jio._extract_historical_headers, (pn, "# T\n## [1.0] A\n"))) == [["## [2.0] New", "## [1.0] Old"], ["## [1.0] A"]]
    assert list(map(lambda args: jio._wait_win_pipe_data(*args), ((1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (4, 4)), 50.0), (1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (0, 0)), 12.0)))) == [False, True]
    assert (jio._is_win_pipe_empty(-1), jio._sec_attr("_MAX_STOP_RETRIES", 99)) == (False, sec._MAX_STOP_RETRIES)
    with monkeypatch.context() as mp:
        mp.setattr(jio.sys, "platform", "win32")
        mp.setitem(sys.modules, "_winapi", SimpleNamespace())
        mp.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=lambda _fd: 123))
        mp.setattr(jio, "_wait_win_pipe_data", lambda _h, _w, _d: True)
        win_empty = jio._is_win_pipe_empty(0)
        mp.setattr(jio.sys, "platform", "linux")
        lin_empty = jio._is_win_pipe_empty(-1)
    assert (win_empty is True, lin_empty is False) == (True, True)
    assert list(map(lambda v: jio._pos_int(v, 99), (1, 0))) == [1, 99]
    assert list(map(jio._nonneg_int, (True, -1, 5))) == [0, 0, 5]
    assert (isinstance(jio._first_env_temp(), str), os.path.basename(jio._ensure_hooks_subdir(str(tmp_path / "nk_hooks"))), jio._resolve_conv_id(None, {}, env={}).startswith("default_")) == (True, "nk_hooks", True)


def test_g2_fast_jio_stop_latch_and_transcript_helpers(tmp_path: Path) -> None:
    """[C-023][C-025] Verify json_io stop latches, queue/compact helpers, Z3 profile pickers, and stop verification."""
    from _internal.nk_hook_gate import json_io as jio

    (tmp_path / "del_rt_j.json").write_text("x", encoding="utf-8")
    (tmp_path / "del_rt_u.json").write_text("x", encoding="utf-8")
    (tmp_path / "jio_tp_m.jsonl").write_text("x", encoding="utf-8")
    (tmp_path / "jio_ev.jsonl").write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")
    (tmp_path / "loc_ok.jsonl").write_text("x", encoding="utf-8")
    assert list(map(lambda p: jio._unlink_retry_file_safe(p, lambda _p: False), (Path("C:/absent_retry.json"), tmp_path / "del_rt_j.json"))) == [False, True]
    assert list(map(lambda p: jio._unlink_stop_latches(p[0], p[1], lambda _p: False), ((tmp_path / "a.json", tmp_path / "b.json"), (tmp_path / "del_rt_u.json", tmp_path / "no_q_u.json")))) == [False, True]
    for fn, args, exp in (
        (jio._read_queue_via_module, (tmp_path / "no_q_jio", "cid_x"), None),
        (jio._is_compact_pause_active, (tmp_path, "default_x", tmp_path, lambda _p: None), False),
        (jio._has_valid_session_grant, (tmp_path, "cid_no_gr"), False),
        (jio._eval_autonomous_queue_continuation, (tmp_path, "default_x", tmp_path, lambda _p: None), None),
        (jio._is_terminal_stop, ("MAX_STEPS", False), True),
        (jio._flush_deferred_z2_idle, (tmp_path / "no_z2_proj", "default_x"), None),
    ):
        assert fn(*args) == exp
    assert len(jio._queue_progress_signature({"pending_lanes": ["a"]})) > 0
    acs_cfg = {"autonomous_context_shield": {"z1": 1}, "profiles": {"carbon": {"autonomous_context_shield": {"z2": 2}}}}
    assert list(map(lambda k: jio._pick_acs_profile_block(acs_cfg).get(k), ("z1", "z2"))) == [1, 2]
    assert list(map(lambda p: jio._parse_stop_bool(p[0], default=p[1]), ((None, True), (2, False), ("maybe", True), (True, False), ("false", True)))) == [True, True, True, True, False]
    assert list(map(lambda p: jio._locate_tp_if_missing(SimpleNamespace(locate_transcript=lambda _a, _c, r=p[0]: r), None, p[1], lambda _p: False), ((({}, 1), "cid_1"), (({"transcript_path": ""}, 0), "c_emp"), (({"transcript_path": str(tmp_path / "loc_ok.jsonl")}, 0), "c_ok")))) == [None, None, tmp_path / "loc_ok.jsonl"]
    assert list(map(lambda a: jio._resolve_stop_msg_and_tp(*a)[1], ((None, "hi", "cid_1", lambda _p: False, lambda _p: ""), (tmp_path / "jio_tp_m.jsonl", "", "cid_1", lambda _x: False, lambda _x: "done")))) == ["hi", "done"]
    assert list(map(lambda a: jio._verify_stop_evidence(*a[:4], tmp_path, lambda _p: False, lambda _p, s=a[4]: s)[0], ((tmp_path / "miss_tp.jsonl", "ok", "default_x", {}, ""), (tmp_path / "jio_ev.jsonl", "", "c1", {"verifiedExitZero": True}, "done"), (None, "m", "c1", {"verifiedExitZero": False}, "")))) == [False, False, False]
    assert jio._extract_stop_flags({"terminationReason": "NO_TOOL_CALL", "continuationActive": True, "fullyIdle": "false"}) == ("NO_TOOL_CALL", True, False)
    for fn, nat, r_f, q_f in (
        (jio._allow_terminal_stop, True, tmp_path / "no_r_j.json", tmp_path / "no_q_j.json"),
        (jio._allow_terminal_stop, False, tmp_path / "no_r_j2.json", tmp_path / "no_q_j2.json"),
        (jio._allow_stop_on_compact_pause, True, tmp_path / "no_r_j.json", tmp_path / "no_q_j.json"),
        (jio._allow_stop_on_compact_pause, False, tmp_path / "no_r_j2.json", tmp_path / "no_q_j2.json"),
    ):
        assert fn(SimpleNamespace(native_contract=nat), r_f, q_f, lambda _p: False) == 0
    assert jio._prepare_stop_tp_msg({"content": "hi"}, "default_x", tmp_path, tmp_path, lambda _p: False, lambda _p: "")[1] == "hi"
    assert (jio._fg_metrics_hit_z3({"last_actual_tokens": 9999999}, None), jio._is_fastguard_z3_active(tmp_path, "c_z3_t", lambda _p: {"is_z3": True}), jio._is_fastguard_z3_active(tmp_path, "c_z3_f", lambda _p: {"last_actual_tokens": 0, "steps": 0})) == (True, True, False)


def test_g2_fast_iaf_oracle_lock_and_chain_anchor(tmp_path: Path) -> None:
    """[C-023][C-025] Verify integrity_and_fasttrack oracle_lock verification and commit_train chain anchor checks."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    repo = _make_g2_repo(tmp_path, "repo_iaf_ol")
    t_file = repo / "tests" / "test_x.py"
    t_file.write_text("assert True\n", encoding="utf-8")
    f_map = {"tests/test_x.py": hashlib.sha256(t_file.read_bytes()).hexdigest()}
    lock_file = repo / "nk_tracking" / "oracle_lock.json"
    lock_file.write_text(json.dumps({"files": f_map, "combined_sha256": hashlib.sha256(json.dumps(f_map, sort_keys=True).encode("utf-8")).hexdigest()}), encoding="utf-8")
    assert iaf._verify_oracle_lock_files(repo, lock_file) == []
    t_file.write_text("assert False\n", encoding="utf-8")
    assert len(iaf._verify_oracle_lock_files(repo, lock_file)) == 1
    assert list(map(iaf._is_valid_sha256_hex, ("a" * 64, "zz"))) == [True, False]
    assert iaf._is_contained_path(tmp_path / "sub" / "a.py", tmp_path) is True
    assert list(map(lambda rel: iaf._has_reparse_chain_rel(tmp_path, rel), ("C:/no_such_abs_iaf", "../no_such_rel"))) == [False, False]
    (tmp_path / "iaf_t" / "tests").mkdir(parents=True)
    (tmp_path / "iaf_t" / "tests" / "t.py").write_text("x=1\n", encoding="utf-8")
    assert iaf._resolve_lock_target("../../escape.py", tmp_path / "tests", tmp_path)[1].startswith("oracle_lock path escape")
    assert iaf._resolve_lock_target("missing.py", tmp_path / "tests", tmp_path)[1].startswith("oracle_lock missing")
    assert iaf._resolve_lock_target("t.py", tmp_path / "iaf_t" / "tests", tmp_path / "iaf_t")[0] == (tmp_path / "iaf_t" / "tests" / "t.py").resolve()
    (tmp_path / "iaf_e").mkdir()
    (tmp_path / "iaf_e" / "a.py").write_text("x=1\n", encoding="utf-8")
    assert list(map(lambda p: iaf._verify_single_oracle_entry("a.py", p[0], tmp_path / "iaf_e", tmp_path / "iaf_e")[1].startswith(p[1]), (("bad_hex", "oracle_lock invalid SHA"), ("0" * 64, "oracle_lock SHA-256 mismatch")))) == [True, True]
    assert iaf._verify_single_oracle_entry("a.py", hashlib.sha256(b"x=1\n").hexdigest(), tmp_path / "iaf_e", tmp_path / "iaf_e")[1] is None
    assert list(map(lambda a: iaf._verify_combined_oracle_sha(*a), (({}, {}, {}, True), ({"combined_sha256": "bad"}, {"a": "1"}, {"a": "1"}, False), ({"combined_sha256": "0" * 64}, {"a": "1"}, {"a": "1"}, False)))) == [None, "oracle_lock missing or invalid combined_sha256", "oracle_lock combined_sha256 mismatch"]
    (tmp_path / "bad_ol.json").write_text("{bad", encoding="utf-8")
    (tmp_path / "list_ol.json").write_text("[1]", encoding="utf-8")
    (tmp_path / "emp_ol.json").write_text('{"files":{}}', encoding="utf-8")
    for p, exp in ((tmp_path / "no_ol.json", []), (tmp_path / "bad_ol.json", ["Invalid JSON in oracle_lock.json"]), (tmp_path / "list_ol.json", ["Invalid root object in oracle_lock.json"]), (tmp_path / "emp_ol.json", ["oracle_lock missing or empty files mapping"])):
        assert iaf._verify_oracle_lock_files(tmp_path, p) == exp
    for hist, saved, payload, exp in (
        ([{"seq": 2}], {"commit_train_seq": "bad"}, {}, "invalid saved commit_train_seq: 'bad'"),
        ([{"seq": 2}], {"commit_train_seq": 2}, {}, "commit_train seq did not advance (2 <= 2)"),
        ([{"seq": 5}], {"commit_train_seq": 3}, {}, "saved commit_train_head_hash mismatch"),
        ([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": 0, "commit_train_head_hash": "b" * 64}, {}, "saved commit_train_head_hash mismatch"),
        ([{"seq": 1, "record_hash": "a" * 64, "staging_manifest_sha256": "bad"}], {"commit_train_seq": 0, "commit_train_head_hash": iaf.GENESIS_HASH}, {}, "chain_anchor_sha256 does not match latest verified commit"),
        ([{"seq": 1, "record_hash": "a" * 64, "staging_manifest_sha256": "c" * 64, "chain_anchor_sha256": "d" * 64}], {"commit_train_seq": 0, "commit_train_head_hash": iaf.GENESIS_HASH}, {"chain_anchor_sha256": "d" * 64}, None),
    ):
        assert iaf._check_chain_and_latest_anchor(hist, saved, payload) == exp
    assert iaf.verify_valid_advanced_anchor(tmp_path, {}, {}, oracle_lock_violations=["x"], history_violations=[])[2]["reason"] == "oracle_lock or history violations non-empty"
    assert iaf.verify_valid_advanced_anchor(tmp_path, {}, {}, oracle_lock_violations=[], history_violations=[], key_path=tmp_path / "no_k.key")[1] == "VIOLATION"


def test_g2_fast_iaf_integrity_init_drift_and_cache(tmp_path: Path) -> None:
    """[C-023][C-025] Verify integrity_and_fasttrack integrity init/check/tamper, drift, and session snapshot cache."""
    from _internal.nk_common import commit_train_store as cts
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, json_io as jio

    repo = _make_g2_repo(tmp_path, "repo_int")
    (repo / "nk_tracking" / "checkpoint_1.json").write_text('{"c":1}', encoding="utf-8")
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    uninit, rc_u = iaf._handle_integrity("cid_uninit", repo, init_mode=False, check_mode=True)
    init_res, rc_i = iaf._handle_integrity("cid_ok", repo, init_mode=True, check_mode=False)
    chk_res, rc_c = iaf._handle_integrity("cid_ok", repo, init_mode=False, check_mode=True)
    (repo / "nk_tracking" / "checkpoint_1.json").unlink()
    tamp_res, tamp_rc = iaf._handle_integrity("cid_ok", repo, init_mode=False, check_mode=True)
    cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="M1", committed_files=["nk_tracking/checkpoint_1.json"], deleted_files=[], staging_manifest_sha256="a" * 64)
    hk_dir = Path(jio._get_hooks_temp_dir_str())
    (hk_dir / "cid_corr_integrity.json").write_text("[1]", encoding="utf-8")
    corr1, _ = iaf._handle_integrity("cid_corr", repo, init_mode=False, check_mode=True)
    sn1, hit1 = iaf.compute_or_load_session_start_snapshot(repo, lambda: {"x": 1}, now_ts=100.0)
    sn2, hit2 = iaf.compute_or_load_session_start_snapshot(repo, lambda: {"x": 2}, now_ts=105.0)
    cached_ok = {"cached_at": 95.0, "oracle_lock_sha256": "o", "hooks_json_sha256": "h", "commit_train_seq": 5, "commit_train_head_hash": "hash5", "dir_mtimes": {"scripts": [1, 2, 3]}}
    live_st = ("o", "h", {"scripts": [1, 2, 3]}, 5, "hash5")
    assert (rc_u, uninit["status"], rc_i, init_res["status"], rc_c, chk_res["passed"]) == (1, "UNINITIALIZED", 0, "INITIALIZED", 0, True)
    assert (tamp_rc, bool(tamp_res["violations"]), corr1["status"]) == (1, True, "CORRUPTED_SNAPSHOT")
    assert (hit1, hit2, sn1["x"] == sn2["x"]) == (False, True, True)
    assert list(map(lambda a: iaf._cached_snapshot_matches(*a), ((cached_ok, live_st, 10.0, 100.0), (cached_ok, live_st, 10.0, 80.0), ({"cached_at": 100.0}, ("a", "b", {}, -1, ""), 10.0, 100.0)))) == [True, False, False]
    assert list(map(lambda h: iaf._hooks_touched_in_range([h], 1, 2), ({"seq": 2, "committed_files": [".agents/hooks.json"]}, {"seq": 2, "committed_files": ["scripts/a.py"], "deleted_files": []}))) == [True, False]
    drift_r = _make_g2_repo(tmp_path, "iaf_drift_r")
    iaf._handle_integrity("c_d1", drift_r, True, False)
    (drift_r / "nk_genome" / "PATCH_NOTES.md").unlink()
    for fn, args, exp in (
        (iaf._handle_fasttrack, ("cid_ft_iaf", {"tool_name": "read_file"}), {}),
        (iaf._oracle_lock_sha256, (tmp_path / "no_ol_dir",), hashlib.sha256(b"").hexdigest()),
        (iaf._scan_dir_fingerprint, (tmp_path / "no_fp_dir",), [-1, -1, -1]),
        (iaf._try_load_cached_snapshot, (Path("C:/no_such_cache.json"), b"k", 10.0, 100.0, ("", "", {}, 0, "")), None),
        (lambda c, r: iaf._handle_integrity(c, r, False, True)[0]["status"], ("c_d1", drift_r), "VIOLATION"),
    ):
        assert fn(*args) == exp


def test_g2_fast_iaf_planner_msg_and_hard_deny(tmp_path: Path) -> None:
    """[C-023][C-025] Verify integrity_and_fasttrack planner tail reader, hard deny events, and temp script scan."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, json_io as jio, shell_parser as sp

    repo = _make_g2_repo(tmp_path, "repo_iaf_pl")
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    iaf._record_hard_deny_event("cid_hd", "write_file", "rsn", "RC", "echo hi")
    iaf._record_hard_deny_event("c_hd_iaf", "run_command", "r", "CODE", "cmd")
    hd_lines = [json.loads(line) for line in (Path(jio._get_hooks_temp_dir_str()) / "hard_denies_cid_hd.jsonl").read_text(encoding="utf-8").splitlines()]
    tp_pl = tmp_path / "tp_pl.jsonl"
    tp_pl.write_text(json.dumps({"type": "USER_INPUT", "content": "u"}) + "\n" + json.dumps({"type": "PLANNER_RESPONSE", "content": "real plan"}) + "\n", encoding="utf-8")
    (tmp_path / "emp_pl.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "win_off.jsonl").write_text("a\nb\n", encoding="utf-8")
    (tmp_path / "pl_big.jsonl").write_text("x" * 70000 + '\n{"source":"ASSISTANT","content":"win_pl"}\n', encoding="utf-8")
    (tmp_path / "sp_bad.ps1").write_text("Set-Content scripts/a.py x\n", encoding="utf-8")
    (tmp_path / "sp_ok.ps1").write_text("Get-Content scripts/a.py\n", encoding="utf-8")
    for line, exp in (("   ", ""), ("{bad", ""), ("[1]", ""), ('{"type":"GENERIC","source":"MODEL","content":"skip"}', ""), ('{"source":"ASSISTANT","content":"hello plan"}', "hello plan"), ('{"type":"PLANNER_RESPONSE","content":"   "}', "")):
        assert iaf._planner_content_from_line(line) == exp
    assert iaf._planner_content_from_line('{"type":"USER_INPUT","content":"u"}') == ""
    assert list(map(iaf._scan_lines_for_planner, (['{"source":"USER","content":"u"}', '{"source":"ASSISTANT","content":"ok"}'], ['{"type":"USER_INPUT","content":"u"}']))) == ["ok", ""]
    assert (iaf._read_planner_window_lines(tmp_path / "no_pl.jsonl", 0), iaf._read_planner_window_lines(tmp_path / "win_off.jsonl", 1)) == (None, ["b"])
    assert (iaf._extract_last_planner_message(tp_pl), iaf._extract_last_planner_message(tmp_path / "no_pl.jsonl"), iaf._extract_last_planner_message(tmp_path / "emp_pl.jsonl"), iaf._extract_last_planner_message(tmp_path / "pl_big.jsonl")) == ("real plan", "", "", "win_pl")
    assert iaf._read_last_telemetry_line(repo / "nk_tracking" / "rsi_telemetry.jsonl") == '{"ev":"ok"}' and (hd_lines[0]["tool"], hd_lines[0]["command_snippet"]) == ("write_file", "echo hi")
    assert (sp._inspect_temp_shell_script_content(str(tmp_path / "sp_bad.ps1"), tmp_path), sp._inspect_temp_shell_script_content(str(tmp_path / "sp_ok.ps1"), tmp_path), sp._inspect_temp_shell_script_content(str(tmp_path), tmp_path)) == (True, False, True)


def test_g2_fast_se_tokens_metrics_and_anchors(
    stop_se_ro_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify stop_evidence token extraction, byte-offset metrics, and anchors."""
    from _internal.nk_hook_gate import stop_evidence as se

    repo, _, _, _, tp_se, _ = stop_se_ro_ws
    anc = tmp_path / "anc_se.jsonl"
    anc.write_text('{"seq": 1}\n{corrupt\n', encoding="utf-8")
    (tmp_path / "anc_ok_se.jsonl").write_text('{"seq": 1}\n{"seq": 2}\n', encoding="utf-8")
    (tmp_path / "se_bad_anc.jsonl").write_text("bad_line\n[1]\n", encoding="utf-8")
    (tmp_path / "se_tot.jsonl").write_text('{"usage":{"input_tokens":30,"cache_read_tokens":12}}\n', encoding="utf-8")
    (tmp_path / "se_emp.jsonl").write_text("", encoding="utf-8")
    (se._get_hooks_temp_dir() / "fastguard_cid_se_tr.json").write_text('{"byte_offset":999,"compaction_epoch":2}', encoding="utf-8")
    (tmp_path / "se_tr.jsonl").write_text('{"usage":{"input_tokens":5}}\n', encoding="utf-8")
    (tmp_path / "se_sa_r" / "nk_tracking" / "sessions" / "cid_s_ok").mkdir(parents=True)
    (tmp_path / "se_sa_r" / "nk_tracking" / "sessions" / "cid_s_ok" / "session_anchor.jsonl").write_text('{"milestone_id":"NK-ACS-AUTO","turn":2,"timestamp":10}\n{"milestone_id":"M-REAL","turn":3,"timestamp":20}\n', encoding="utf-8")
    for pay, exp in (({"usage": {"input_tokens": 100, "cache_read_tokens": 50}}, 150), ({"actual_context_tokens": 2000}, 2000), ({"promptTokenCount": 10, "cachedContentTokenCount": 5}, 10), ({}, None), ({"usage": {"input_tokens": 10, "cache_read_tokens": 5}}, 15)):
        assert se._stop_extract_tokens(pay) == exp
    assert list(map(lambda a: se._stop_scan_lines_for_metrics(*a), ((b"no_newline", 1, 2, 3, False), (b"\n{bad\n[1]\n" + json.dumps({"source": "SYSTEM", "type": "COMPACTION"}).encode() + b"\n", 10, 5, 1, True)))) == [(1, 2, 3), (0, 0, 1)]
    assert list(map(se._stop_parse_iso_ns, ({"timestamp_ns": 1700000000000000000}, {"timestamp": 10.0}, {"timestamp": "bad_iso"}, {}))) == [1700000000000000000, 10_000_000_000, 0, 0]
    assert se._stop_parse_iso_ns({"timestamp": "2026-01-01T00:00:00Z"}) > 0
    assert list(map(lambda p: se._stop_read_tokens_and_epoch(p, "c1"), (tmp_path / "miss.jsonl", tmp_path / "se_emp.jsonl"))) == [(0, 0, 0), (0, 0, 0)]
    assert list(map(lambda a: se._stop_read_tokens_and_epoch(a[0], a[1])[a[2]], ((tp_se, "c1", 0), (tmp_path / "se_tot.jsonl", "c1", 0), (tmp_path / "se_tr.jsonl", "cid_se_tr", 2)))) == [325, 42, 3]
    assert list(map(se._stop_read_tail_dicts, (anc, tmp_path / "no_anc_se.jsonl", tmp_path / "se_bad_anc.jsonl"))) == [[], [], []]
    assert se._stop_read_tail_dicts(tmp_path / "anc_ok_se.jsonl", max_bytes=4096)[-1]["seq"] == 2
    assert list(map(lambda a: se._pick_fallback_mid(*a), (("NK-CUSTOM", ""), ("", "NK-LOC"), ("", "")))) == ["NK-CUSTOM", "NK-LOC", ""]
    assert list(map(se._sanitize_anchor_conv_id, ("default_x", "../bad", "cid_ok"))) == ["", "", "cid_ok"]
    assert list(map(lambda a: se._select_anchor_mid(*a), (("NK-LND", 5, "", 0, "NK-PROMO", 10, ""), ("", 0, "NK-GEN", 5, "NK-PROMO", 10, "")))) == ["NK-PROMO", "NK-PROMO"]
    for pay, cid, g1, g2, g3, g4, exp in (
        ({"turn": 2, "conversation_id": "c1"}, "c1", 0, 5, False, 0, (True, 2)),
        ({}, "c1", 0, 5, True, 3, (True, 3)),
        ({"turn": 2, "conversation_id": "other"}, "c1", 0, 5, False, 0, (False, 0)),
    ):
        assert se._extract_global_turn(pay, cid, g1, g2, g3, g4) == exp
    for fn, args, exp in (
        (se._scan_session_anchor_meta, (tmp_path, "", 5, False, 1), ("", 0, "", 0, False, 1)),
        (lambda r, c: se._scan_session_anchor_meta(r, c, 5, False, 1)[2], (tmp_path / "se_sa_r", "cid_s_ok"), "M-REAL"),
        (lambda rows: se._find_latest_promo_mid(rows)[0], ([{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-P1", "timestamp": 10.0}],), "NK-P1"),
        (se._find_latest_promo_mid, ([{"event": "OTHER", "milestone_id": "X"}],), ("", 0)),
    ):
        assert fn(*args) == exp


def _probe_stop_batch_mutex(nsg: Any, se: Any, monkeypatch: pytest.MonkeyPatch, repo: Path) -> Tuple[bool, bool]:
    norm = os.path.realpath(str(repo)).lower().replace("/", "\\").rstrip("\\")
    with nsg.FailClosedNamedMutex(f"Local\\NK_RepoBatchLock_{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}", wait_ms=50) as b_mtx:
        b_yes = bool(b_mtx._acquired and se._stop_is_batch_mutex_or_wal_busy([repo]))
        px_busy = False
        if sys.platform == "win32":
            with monkeypatch.context() as mp:
                mp.setattr(se.sys, "platform", "linux")
                px_busy = se._stop_is_batch_mutex_or_wal_busy([repo])
    return b_yes, px_busy


def test_g2_fast_se_idle_checkpoint_and_z3_zones(
    stop_se_mut_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify stop_evidence idle checkpoint spawn, WAL/mutex, and Z3 checks."""
    from _internal.nk_common import nvme_storage_guards as nsg
    from _internal.nk_hook_gate import stop_evidence as se

    repo, _, hooks_d, _, _, sub_tp = stop_se_mut_ws
    se._maybe_spawn_stop_idle_checkpoint("cid_sub", repo, sub_tp, {})
    sub_ckpt_exists = (hooks_d / "stop_ckpt_cid_sub.json").exists()
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"profiles": {"generation": {"autonomous_context_shield": {"z1_tokens": 50, "z2_steps": 10}}}}), encoding="utf-8")
    (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-GEN-6.0", "timestamp": "2026-11-29T10:00:00Z", "turn": 2, "conversation_id": "cid_se"}) + "\n", encoding="utf-8")
    tp_idle = tmp_path / "tp_idle.jsonl"
    line1 = '{"type":"USER_INPUT"}\n'
    tp_idle.write_text(line1 + json.dumps({"input_tokens": 120, "cache_read_tokens": 30}) + "\n", encoding="utf-8")
    (hooks_d / "fastguard_cid_se.json").write_text(json.dumps({"byte_offset": len(line1.encode("utf-8")), "last_actual_tokens": 10, "steps": 1, "compaction_epoch": 1}), encoding="utf-8")
    b_yes, px_busy = _probe_stop_batch_mutex(nsg, se, monkeypatch, repo)
    spawned: List[List[str]] = []
    monkeypatch.setattr(se, "_resolve_stop_handoff_script", lambda: repo / "scripts" / "nk_session_handoff.py")
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
    se._maybe_spawn_stop_idle_checkpoint("cid_se", repo, tp_idle, {})
    with monkeypatch.context() as mp:
        mp.setattr(se, "_stop_read_anchor_meta", lambda *_a, **_kw: ("M0", 0))
        se._maybe_spawn_stop_idle_checkpoint("cid_se0", repo, tp_idle, {})
        mp.setattr(se, "_stop_read_anchor_meta", lambda *_a, **_kw: ("M1", 1))
        se._maybe_spawn_stop_idle_checkpoint("cid_se1", repo, tp_idle, {})
    (tmp_path / "se_thr_d" / "nk_genome" / "configs").mkdir(parents=True)
    (tmp_path / "se_thr_d" / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield":{"z1_tokens":111,"z2_steps":22}}', encoding="utf-8")
    assert all((not sub_ckpt_exists, len(spawned) == 3, "--turn" in spawned[0], "--turn" not in spawned[1], "--turn" in spawned[2], "1" in spawned[2], (hooks_d / "stop_ckpt_cid_se.json").is_file()))
    assert list(map(se._stop_load_idle_thresholds, (repo, tmp_path / "se_thr_d"))) == [(50, 10), (111, 22)]
    assert se._stop_load_idle_thresholds(tmp_path / "no_thr_se")[0] > 0
    assert list(map(lambda a: se._stop_read_anchor_meta(*a), (([repo], {}, "cid_se", 0), ([tmp_path / "no_r_se"], {}, "cid_none")))) == [("NK-GEN-6.0", 2), ("NK-ACS-AUTO", 1)]
    assert (b_yes, px_busy) == (True, False)
    assert list(map(lambda d: se._stop_is_batch_mutex_or_wal_busy([d]), (repo, tmp_path))) == [False, False]
    assert list(map(lambda p: se._is_fastguard_z3_active(tmp_path, p[0], p[1], repo), (("c0", lambda _p: None), ("c1", lambda _p: {"is_z3": True}), ("c2", lambda _p: {"compaction_epoch": 2, "z3_pre_epoch": 2}), ("c3", lambda _p: {"last_actual_tokens": 500_000}), ("c4", lambda _p: {"steps": 300}), ("c5", lambda _p: {"last_actual_tokens": 10, "steps": 2})))) == [False, True, True, True, True, False]
    assert list(map(se._stop_is_verified_compaction, ({"source": "SYSTEM", "type": "COMPACTION"}, {"source": "USER", "type": "COMPACTION"}))) == [True, False]
    assert list(map(lambda a: se._is_terminal_stop(*a), (("END_TURN", True), ("MAX_STEPS", False)))) == [True, True]
    assert list(map(lambda p: se._parse_stop_bool(p[0], default=p[1]), (("true", False), (1, False), ("no", True)))) == [True, True, False]
    assert list(map(lambda a: se._pos_idle_val(*a), ((True, 7), (False, 9)))) == [7, 9]
    assert se._stop_pick_acs({"autonomous_context_shield": {"z1_tokens": 99}}, "generation")["z1_tokens"] == 99
    for fn, args, exp in (
        (se._stop_pick_acs, ("bad", "generation"), None),
        (se._lookup_stop_tp_path, ("default_123",), None),
        (se._resolve_stop_tp_path, ("c1", tmp_path / "no_tp.jsonl"), None),
        (lambda: se._verify_stop_evidence(None, "ok", "default_x", {"verifiedExitZero": False}, repo, lambda _p: False, lambda _p: "")[0], (), False),
        (lambda: se._resolve_stop_handoff_script() is not None, (), True),
    ):
        assert fn(*args) == exp


def test_g2_fast_se_cli_queues_and_stop_caps(
    stop_se_mut_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify stop_evidence CLI, queue stall cap, Z3 pause, and retry cap."""
    from _internal.nk_common import oracle_lock as aq, session_grant_store as sgs
    from _internal.nk_hook_gate import stop_evidence as se

    repo, _, hooks_d, key_p, _, _ = stop_se_mut_ws
    args_se = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")
    sgs.issue_session_grant(repo, "cid_q2", "a" * 64, "a" * 64, max_promotions=5, key_path=key_p)
    aq.save_queue_state(repo, {"queue_id": "q1", "conv_id": "cid_q2", "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["lane_b"], "completed_lanes": []}, key_path=key_p)
    (hooks_d / "fastguard_cid_q2.json").write_text(json.dumps({"compaction_epoch": 1, "is_z3": False}), encoding="utf-8")
    buf, writes_q, decs_q, outs = io.StringIO(), [], [], {}
    with contextlib.redirect_stdout(buf):
        se._handle_stop_evidence_cli(args_se, "cid_somega_1", {"content": "Status CONVERGED_OPTIMAL"}, False)
        outs["s1"] = json.loads(buf.getvalue())["decision"]
        for _ in range(4):
            buf.seek(0)
            buf.truncate(0)
            se._handle_stop_evidence_cli(args_se, "cid_q2", {"content": "Wave step idle."}, False)
            decs_q.append(json.loads(buf.getvalue()))
        (hooks_d / "fastguard_cid_cp.json").write_text(json.dumps({"is_z3": True}), encoding="utf-8")
        buf.seek(0)
        buf.truncate(0)
        rc_cp1 = se._handle_stop_evidence_cli(args_se, "cid_cp", {"content": "100% PASS"}, False)
        outs["cp1"] = json.loads(buf.getvalue())["decision"]
        (hooks_d / "fastguard_cid_cp.json").unlink()
        aq.save_queue_state(repo, {"queue_id": "qc", "conv_id": "cid_cp", "status": "PAUSED_COMPACT", "pending_lanes": ["l1"]}, key_path=key_p)
        for key_o, cid_o, msg_o, mal_o in (("cp2", "cid_cp", {"content": "100% PASS"}, False), ("a6_1", "cid_a6", {"content": "100% PASSED"}, False), ("a6_2", "cid_a6", {"content": "100% PASSED"}, False), ("parse", "cid_sb", {}, True)):
            buf.seek(0)
            buf.truncate(0)
            outs[f"rc_{key_o}"] = se._handle_stop_evidence_cli(args_se, cid_o, msg_o, mal_o)
            outs[key_o] = buf.getvalue()
        buf.seek(0)
        buf.truncate(0)
        rc_clean = se._handle_stop_evidence_cli(SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=False, native_contract=False, event="Stop"), "cid_sb", {"terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "content": "done"}, False)
        outs["clean"] = buf.getvalue().strip()
        buf.seek(0)
        buf.truncate(0)
        rc_qo = se._emit_queue_continuation_or_allow(SimpleNamespace(native_contract=True), tmp_path / "qc.json", "q_go", {"max_promotions": 5}, lambda _p: {"waves": 2, "stalls": 0, "progress_sig": "x"}, lambda _p, d: writes_q.append(d), lambda _p: False)
        outs["qo"] = json.loads(buf.getvalue())["decision"]
    assert outs["s1"] == "continue"
    assert list(map(itemgetter("decision"), decs_q)) == ["continue", "continue", "continue", "allow"]
    assert f"queue_stall cap={se._MAX_QUEUE_STALLS} reached" in decs_q[-1]["reason"]
    assert rc_cp1 == outs["rc_cp2"] == 0
    assert (outs["cp1"], json.loads(outs["cp2"])["decision"]) == ("allow", "allow")
    assert list(map(lambda k: json.loads(outs[k])["decision"], ("a6_1", "a6_2"))) == ["continue", "allow"]
    assert "[UNVERIFIED_CLAIM_STOP_CAP_REACHED]" in json.loads(outs["a6_2"])["reason"]
    assert outs["rc_parse"] == rc_clean == 0
    assert ("Malformed" in outs["parse"], outs["clean"]) == (True, "{}")
    assert (rc_qo, outs["qo"], writes_q[0]["waves"]) == (0, "continue", 3)


def test_g2_fast_se_emit_warnings_and_queue_cont(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026][C-030][C-082] Verify stop_evidence queue continuation caps, stop warn/retry, and cert stop gates."""
    from _internal.nk_hook_gate import constants as hc, pregate_stop as ps, stop_evidence as se

    def _boom_popen(*_a: Any, **_kw: Any) -> Any:
        raise OSError("spawn_fail")

    (tmp_path / "nk_genome" / "configs").mkdir(parents=True)
    (tmp_path / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield":{"z1_tokens":10,"z2_steps":10}}', encoding="utf-8")
    (tmp_path / "hk_se_err").mkdir()
    tp_err = tmp_path / "tp_se_err.jsonl"
    tp_err.write_text('{"input_tokens": 50}\n', encoding="utf-8")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hk_se_err"))
    monkeypatch.setattr(se, "_resolve_stop_handoff_script", lambda: tmp_path / "nk_session_handoff.py")
    monkeypatch.setattr("subprocess.Popen", _boom_popen)
    err_ckpt = io.StringIO()
    with contextlib.redirect_stderr(err_ckpt):
        se._maybe_spawn_stop_idle_checkpoint("cid_se_err", tmp_path, tp_err, {})
    assert "[STOP-CKPT-WARN]" in err_ckpt.getvalue()
    assert all((not hc._CERT_RE.search("non è tutto verificato"), not ps._STOP_CERT_FAST_RE.search("non è tutto verificato"), bool(ps._STOP_CERT_FAST_RE.search(ps._strip_stop_code_spans("tutto è verificato"))), bool(ps._STOP_CERT_FAST_RE.search(ps._strip_stop_code_spans("> CONVERGED_OPTIMAL"))), bool(ps._STOP_CERT_FAST_RE.search(ps._strip_stop_code_spans("`100% PASS`")))))
    with contextlib.redirect_stdout(io.StringIO()):
        assert se._emit_queue_continuation_or_allow(SimpleNamespace(native_contract=False), tmp_path / "qc1.json", "q_go", {"max_promotions": 2, "pending_lanes": ["a"]}, lambda _p: {"waves": 0, "stalls": 0, "progress_sig": ""}, lambda _p, _d: None, lambda _p: False) == 0
        assert se._emit_queue_continuation_or_allow(SimpleNamespace(native_contract=True), tmp_path / "qc2.json", "q_cap", {"max_promotions": 2, "pending_lanes": ["a"]}, lambda _p: {"waves": 2, "stalls": 0}, lambda _p, _d: None, lambda _p: False) == 0
        assert se._emit_queue_continuation_or_allow(SimpleNamespace(native_contract=False), tmp_path / "qc3.json", "q_st", {"max_promotions": 10, "pending_lanes": ["a"]}, lambda _p: {"waves": 1, "stalls": 99, "progress_sig": se._queue_progress_signature({"pending_lanes": ["a"]})}, lambda _p, _d: None, lambda _p: False) == 0
        assert se._emit_stop_warn_or_retry(SimpleNamespace(shadow=True, enforce_stop=False, event="Stop", native_contract=True), tmp_path / "sr1.json", "h1", "w1", lambda _p: {}, lambda _p, _d: None, lambda _p: False, lambda *_a: None, "c1") == 0
        assert se._emit_stop_warn_or_retry(SimpleNamespace(shadow=False, enforce_stop=True, event="Stop", native_contract=False), tmp_path / "sr2.json", "h2", "w2", lambda _p: {"count": 0}, lambda _p, _d: None, lambda _p: False, lambda *_a: None, "c1") == 0
        assert se._emit_stop_warn_or_retry(SimpleNamespace(shadow=False, enforce_stop=True, event="Stop", native_contract=True), tmp_path / "sr3.json", "h3", "w3", lambda _p: {"count": 999}, lambda _p, _d: None, lambda _p: False, lambda *_a: None, "c1") == 0
        assert se._handle_cert_stop_gate(SimpleNamespace(shadow=False, enforce_stop=False, event="Stop", native_contract=True), None, "PASSED!", "c_cert", {}, tmp_path, tmp_path, tmp_path / "rf.json", tmp_path / "qf.json", lambda _p: {}, lambda _p, _d: None, lambda _p: False, lambda *_a: None, lambda _p: "PASSED!")[0] == 0
        assert se._handle_stop_evidence_cli(SimpleNamespace(project_root=str(tmp_path), shadow=False, enforce_stop=False, event="Stop", native_contract=True), "c_se_bad", {}, True) == 0
        assert se._handle_stop_evidence_cli(SimpleNamespace(project_root=str(tmp_path), shadow=False, enforce_stop=False, event="Stop", native_contract=True), "c_se_term", {"terminationReason": "ERROR"}, False) == 0


def test_g2_fast_cd_root_staging_lane_and_hmac(
    stop_se_mut_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify cli_dispatch root resolution, staging lane gate, and HMAC keys."""
    from _internal.nk_common import lane_registry as lr
    from _internal.nk_hook_gate import cli_dispatch as cd

    repo, ok_f, *_ = stop_se_mut_ws
    lr.register_lane(repo, "s_fast", "cid_own", base_repo_seq=0)
    try:
        ns_cd = SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(repo), native_contract=True)
        ok_stg = json.loads(cd._fast_staging_write_gate_resp(ns_cd, {"tool_name": "write_file", "tool_input": {"Path": str(repo / ".staging" / "lanes" / "s_fast" / "scripts" / "ok.py")}}, conv_id="cid_own"))
        den_stg = json.loads(cd._fast_staging_write_gate_resp(ns_cd, {"tool_name": "write_file", "tool_input": {"Path": str(repo / ".staging" / "lanes" / "s_fast" / "scripts" / "ok.py")}}, conv_id="cid_foreign"))
    finally:
        lr.release_lane(repo, "s_fast", None, force=True)
    assert (ok_stg, den_stg.get("decision")) == ({"decision": "allow"}, "deny")
    (tmp_path / "cd_stg_m" / ".staging").mkdir(parents=True)
    (tmp_path / "cd_nk_sub" / "NK_Hub" / "scripts").mkdir(parents=True)
    assert list(map(cd._match_candidate_hub_root, (tmp_path / "no_cd_root", tmp_path / "cd_stg_m", tmp_path / "cd_nk_sub"))) == [None, tmp_path / "cd_stg_m", (tmp_path / "cd_nk_sub" / "NK_Hub").resolve()]
    assert list(map(cd._collect_proj_root_candidates, ({"workspacePaths": [str(tmp_path), ""], "cwd": str(tmp_path)}, {"workspacePaths": [123, " "], "projectRoot": str(tmp_path)}))) == [[str(tmp_path), str(tmp_path)], [str(tmp_path)]]
    assert list(map(lambda a: cd._resolve_proj_root_path(*a), ((None, {"workspacePaths": ["C:/no_such_dir_cd_xyz"], "cwd": str(tmp_path)}), (str(tmp_path), {})))) == [tmp_path.resolve(), tmp_path.resolve()]
    assert list(map(lambda args: cd._resolve_proj_root_path(*args) is not None, ((None, None), (None, {"workspacePaths": ["a\x00bad", "C:/no_cd_dir_123"]})))) == [True, True]
    assert cd._resolve_proj_root_path(SimpleNamespace(project_root=str(repo)), {}).is_dir() is True
    for pay, nat, exp in (
        ({}, True, {"decision": "allow"}),
        ({"decision": "allow"}, True, {"decision": "allow"}),
        ({"decision": "deny", "reason": "bad"}, True, {"decision": "deny", "reason": "bad"}),
        ({}, False, {}),
    ):
        assert cd._format_write_gate_output(pay, nat) == exp
    for pay, exp in (({"CommandLine": "dir"}, None), ({"path": " a.py"}, None), ({"path": "scripts/a.py"}, None), ({"path": "repo/.staging/lanes/l1/a.py"}, "repo/.staging/lanes/l1/a.py"), ({"path": ["not_str"]}, None), ({"path": "scripts/a.py", "target_file": "scripts/b.py"}, None)):
        assert cd._extract_single_staging_target(pay) == exp
    for raw_p, exp in (("a:b:c", True), (".staging/.wal/x.py", True), (".staging/lanes/l1/a.py", False), ("C:/dev/sub:stream.py", True), ("~/.staging/lanes/a/x.py", True)):
        assert cd._is_unsafe_staging_raw_path(raw_p) is exp
    assert (cd._chain_has_reparse(""), cd._is_valid_hmac_key_file(tmp_path / "miss_hk.key", lambda _p: False)) == (False, False)
    assert list(map(lambda a: cd._resolve_verified_staging_lane(*a), ((str(ok_f), repo), (str(tmp_path / ".staging" / "lanes" / "bad..id" / "x.py"), tmp_path), (str(tmp_path / ".staging" / "lanes" / "l1"), tmp_path), ("scripts/a.py", tmp_path), (str(tmp_path / ".staging" / "lanes" / "l1" / "scripts" / "a.py"), tmp_path)))) == ["l_w3", None, None, None, "l1"]
    cd._ensure_hmac_key_if_missing(lambda: tmp_path / "cd_ek.key", lambda: (tmp_path / "cd_ek.key").write_text("k"), lambda _p: False)
    assert ((tmp_path / "cd_ek.key").is_file(), cd._init_session_hmac_keys_safe()) == (True, None)


def test_g2_fast_cd_ro_deep_and_subpath_guards(
    stop_se_ro_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify cli_dispatch deep/fast RO path evaluation and subpath guards."""
    from _internal.nk_hook_gate import cli_dispatch as cd

    repo, *_ = stop_se_ro_ws
    args_cd = SimpleNamespace(project_root=str(repo), native_contract=True, shadow=False, target="", command="", content="")
    la_sec = os.path.join(os.environ.get("LOCALAPPDATA", "C:/Users/u/AppData/Local"), "nk_hub", "k.key")
    assert list(map(lambda p: json.loads(cd._eval_ro_deep_resp("read_file", {"path": p}, args_cd, {}, "cid_cd1"))["decision"], ("scripts/pkg/a.py", la_sec))) == ["allow", "deny"]
    assert list(map(lambda a: json.loads(cd._fast_readonly_write_gate_resp(args_cd, {"tool_name": "read_file", "tool_input": {"path": a}}, ""))["decision"], ("scripts/a.py", ".env"))) == ["allow", "deny"]
    for cand_s, exp in (("scripts/a.py", False), ("tests/test_x.py", False), (".env", True), ("scripts/../.env", True), ("a.py?x=1", False), ("c:/users/u/appdata/local/nk_hub/k.key", True)):
        assert cd._ro_str_needs_deep_check(cand_s, str(repo), "c:/other") is exp
    assert list(map(lambda s: cd._ro_str_needs_deep_check(s, ()), ("   ", "c:/a.py:ads"))) == [False, True]
    assert list(map(lambda a: cd._ro_val_needs_deep(*a), ((["scripts/a.py", ".env"], (), (), str(tmp_path)), (["scripts/a.py"], ())))) == [True, False]
    assert list(map(lambda q: cd._ro_query_needs_deep(q, ()), ({"Query": "select *"}, {}, {"Query": "c:/users/u/appdata/local/nk_hub/k.key"}))) == [False, False, True]
    hub_wrap = tmp_path / "wrap_cd"
    (hub_wrap / "NK_Hub" / "scripts").mkdir(parents=True)
    assert list(map(lambda a: cd._strip_verified_hub_repo_rel(*a), (("NK_Hub/scripts/a.py", str(hub_wrap)), ("other/a.py", str(hub_wrap)), ("nk_hub/scripts/a.py", "C:/u/AppData/Local")))) == ["scripts/a.py", "other/a.py", "nk_hub/scripts/a.py"]
    assert list(map(lambda a: cd._ro_subpath_hits_nk_hub(*a), (((str(repo) + "/sub/nk_hub/f").replace("\\", "/").lower(), str(repo)), ("c:/r/a.py", None)))) == [True, False]
    out_cd_p = "c:/unrelated_cd_xyz/a.py" if sys.platform == "win32" else "/unrelated_cd_xyz/a.py"
    assert list(map(lambda a: cd._ro_outside_root(*a), ((out_cd_p, str(tmp_path)), ("rel/a.py", "c:/r")))) == [True, False]
    assert list(map(lambda a: cd._low_path_hits_sensitive(*a), (("appdata/local/nk_hub/k", ()), ("p/sub", ("p",))))) == [True, True]
    assert (len(cd._ro_exact_dirs()) >= 1, cd._ro_env_prefixes() is not None) == (True, True)
    for fn, args, exp in (
        (cd._eval_ro_deep_resp, ("read_file", {"path": "scripts/a.py"}, SimpleNamespace(project_root=str(tmp_path), native_contract=True), {}, ""), '{"decision": "allow"}'),
        (cd._eval_ro_deep_resp, ("read_file", {"path": "scripts/a.py"}, SimpleNamespace(project_root=None, native_contract=False), {"projectRoot": str(tmp_path)}, ""), "{}"),
        (cd._fast_readonly_write_gate_resp, (SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(tmp_path), native_contract=True), {"tool_name": "read_resource"}, ""), None),
        (cd._ro_needs_deep_confidentiality_check, ({"path": str(tmp_path / "x")}, str(tmp_path / "y")), True),
    ):
        assert fn(*args) == exp


def test_g2_fast_cd_session_start_gov_and_fasttrack(
    stop_se_mut_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify cli_dispatch SessionStart, governance lock, shadow, and fasttrack."""
    from _internal.nk_hook_gate import cli_dispatch as cd, json_io as jio, orch_tree_state as ots

    repo, *_ = stop_se_mut_ws
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_ft", teamwork_cid="cid_tw")
    cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PreToolUse", project_root=str(repo)), "cid_ft", {"tool_name": "invoke_subagent", "tool_input": {"TypeName": "teamwork"}})
    cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(repo)), "cid_ft", {"tool_name": "invoke_subagent", "tool_input": {"TypeName": "teamwork"}})
    assert ots.load_orch_tree_state(repo)["active_mode"] == "NONE"
    cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(tmp_path)), "c", {"tool_name": "read_file"})
    cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(tmp_path)), "c", {"tool_name": "invoke_subagent", "tool_input": {"TypeName": "research"}})
    cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(tmp_path)), "c", {"tool_name": "invoke_subagent", "tool_input": {"TypeName": "teamwork"}})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cd._handle_session_start(SimpleNamespace(project_root=str(repo), native_contract=False), "cid_z2_defer", {})
        ss_out = json.loads(buf.getvalue())
        buf.seek(0)
        buf.truncate(0)
        rc_sh = cd._emit_shadow_write_gate_resp(SimpleNamespace(subcommand="write-gate", event="PreToolUse", project_root=str(repo), shadow=True, native_contract=True, command="", target="", content=""), "c_w3", {"tool_name": "run_command", "tool_input": {"CommandLine": "rm -rf scripts/"}}, {"decision": "deny"})
        sh_dec = json.loads(buf.getvalue())["decision"]
        rc_ft1 = cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PreInvocation", shadow=False, project_root=str(repo)), "cid_ft_clean", {})
        rc_ft2 = cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PostToolUse", shadow=False, project_root=str(repo)), "cid_ft_clean", {})
    assert (ss_out["status"], "fast_stat" in ss_out, sh_dec) == ("OK", True, "deny")
    assert rc_sh == rc_ft1 == rc_ft2 == 0
    (tmp_path / "cd_bad_gl" / "nk_tracking").mkdir(parents=True)
    (tmp_path / "cd_bad_gl" / "nk_tracking" / "governance_lock.json").write_text("{bad", encoding="utf-8")
    assert list(map(cd._verify_session_governance_lock, (repo, tmp_path / "no_gov_cd"))) == [(True, None), (True, None)]
    assert cd._verify_session_governance_lock(tmp_path / "cd_bad_gl")[0] is False
    assert cd._build_session_start_out(True, True, True, None, "PASS", True, "generation") == {}
    assert cd._build_session_start_out(True, False, False, "bad_gov", "FAIL", False, "generation")["injectSteps"][0]["systemMessage"]["systemMessage"].startswith("[NK-HUB]")
    assert cd._build_session_start_out(False, False, False, "err", "FAIL", False, "generation")["governance_lock_error"] == "err"
    assert cd._build_session_start_out(False, True, True, None, "VALID", True, "generation")["status"] == "OK"
    assert cd._check_shadow_hard_deny_override(SimpleNamespace(command="", target=""), {}, "c1") is None
    assert cd._check_shadow_hard_deny_override(SimpleNamespace(command="echo ~/.gemini/settings.json", target="", project_root=str(tmp_path)), {}, "c1")["reason_code"] == "EX06_READ_DENIED"
    (Path(jio._get_hooks_temp_dir_str()) / "fasttrack_cid_ft_40.json").write_text('{"streak":40}', encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        assert list(map(lambda cmd: cd._emit_shadow_write_gate_resp(SimpleNamespace(command=cmd, target="", event="PreToolUse", native_contract=True, project_root=str(tmp_path)), "c1", {}, {"decision": "deny", "reason": "r"}), ("echo hi", "echo ~/.gemini/settings.json"))) == [0, 0]
        assert list(map(lambda a: cd._handle_fasttrack_cli(*a), ((SimpleNamespace(native_contract=True, event="PreInvocation", shadow=True), "cid_ft_40", {}), (SimpleNamespace(native_contract=True, event="Unknown", shadow=False), "cid_ft_40", {}), (SimpleNamespace(native_contract=False, event="PostToolUse", project_root=str(tmp_path), shadow=False), "cid_ft_raw", {"tool_name": "read_file"})))) == [0, 0, 0]


def test_g2_fast_cd_subcmd_dispatch_and_stdin(
    stop_se_ro_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify cli_dispatch subcommand dispatch, stdin parsing, and fast write-gate."""
    from _internal.nk_hook_gate import cli_dispatch as cd

    repo, *_ = stop_se_ro_ws
    with contextlib.redirect_stdout(io.StringIO()):
        assert list(map(lambda a: cd.dispatch_hook_cli(SimpleNamespace(subcommand=a[0], event="PostToolUse", conversation_id="cid1", target="", command="", init=False, check=False, project_root=str(repo)), stdin_text=a[1], env=FakeHostEnv(a[2])), (("probe", '{"tool_name": "read_file"}', {"NK_HOOK_DEBUG": "1"}), ("unknown_sub", "{}", {})))) == [0, 0]
        assert isinstance(cd.dispatch_hook_cli(SimpleNamespace(subcommand="integrity", event="Unknown", conversation_id="cid1", target="", command="", init=False, check=True, project_root=str(repo)), stdin_text="{}", env=FakeHostEnv({})), int)
        for sub, ev, stdin_t, env in (
            ("probe", "SessionStart", "{}", {}),
            ("fasttrack", "PostToolUse", '{"tool_name":"read_file"}', {}),
            ("session-start", "SessionStart", "{}", {"NK_MODEL_PROFILE": "generation"}),
        ):
            assert cd.dispatch_hook_cli(SimpleNamespace(subcommand=sub, event=ev, project_root=str(tmp_path), native_contract=True, shadow=False, target="", command="", content="", transcript=None, conversation_id="cid_cd_d", init=False, check=False, strict_external=True, ro_only=False, enforce_stop=False), stdin_text=stdin_t, env=env) == 0
        assert cd._handle_pre_invocation_cli(SimpleNamespace(event="PreInvocation", native_contract=True, conversation_id="cid_cd_pi", transcript=None, project_root=str(tmp_path))) == 0
        for ns_d, cid_d, pay_d, mal_d in (
            (SimpleNamespace(subcommand="probe"), "c", {}, False),
            (SimpleNamespace(subcommand="other"), "c", {}, False),
            (SimpleNamespace(subcommand="integrity", project_root=str(tmp_path), init=True, check=False), "cid_cd_int", {}, False),
            (SimpleNamespace(subcommand="browser-loopback", project_root=str(tmp_path), action="status", port=39200, url="http://127.0.0.1:39200", lane_id="", pid=0, native_contract=True, conversation_id="cid_cd_bl"), "cid_cd_bl", {}, False),
            (SimpleNamespace(subcommand="fasttrack", native_contract=True, event="PostToolUse"), "c_ft_d", {"tool_name": "read_file"}, False),
            (SimpleNamespace(subcommand="write-gate", shadow=False, target="", command="", content="", project_root=str(tmp_path), native_contract=True, event="PreToolUse", strict_external=True), "c_wg_d", {}, True),
        ):
            assert cd._dispatch_payload_subcmd(ns_d, cid_d, pay_d, mal_d) == 0
        assert list(map(lambda a: cd._handle_fasttrack_cli(*a), ((SimpleNamespace(native_contract=True, event="PostToolUse"), "cid_cd_ft", {"tool_name": "read_file"}), (SimpleNamespace(native_contract=True, event="PreInvocation", shadow=False), "cid_no_ft_cd", {})))) == [0, 0]
        assert list(map(lambda a: cd._handle_write_gate_cli(SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(tmp_path), native_contract=True, event="PreToolUse", strict_external=True), *a), (("cid_cd_wg", {}, True), ("c_wg", {"tool_name": "write_to_file", "tool_input": {"TargetFile": str(tmp_path / ".staging" / "lanes" / "l1" / "scripts" / "a.py")}}, False)))) == [0, 0]
    assert list(map(cd._parse_stdin_text_payload, ("", "[1]", '{"a": 1}'))) == [({}, False), ({}, True), ({"a": 1}, False)]
    assert (cd._resolve_cli_conv_id(None, {}, {"NK_CONVERSATION_ID": "cid_env_cd"}), cd._resolve_cli_conv_id(None, {}, {}).startswith("default_")) == ("cid_env_cd", True)
    assert list(map(lambda a: cd._extract_shadow_cmd_str(*a), ((SimpleNamespace(command="echo 1"), {}), (SimpleNamespace(command=""), {"tool_name": "manage_task", "tool_input": {"Input": "hi"}}), (SimpleNamespace(command=""), {"tool_name": "read_file", "tool_input": {}})))) == ["echo 1", "hi", ""]
    assert list(map(lambda a: cd._fast_staging_write_gate_resp(*a), ((SimpleNamespace(shadow=True, target="", command="", content=""), {}, ""), (SimpleNamespace(shadow=False, target="", command="", content=""), {"tool_name": "read_file"}, "")))) == [None, None]
    assert cd._fast_staging_write_gate_resp(SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(tmp_path), native_contract=True), {"tool_name": "write_to_file", "tool_input": {"TargetFile": str(tmp_path / ".staging" / "lanes" / "l1" / "scripts" / "a.py")}}, "c_wg") is not None
    assert callable(cd.__getattr__("_handle_stop_evidence_cli"))


def test_g2_fast_pf_cli_parse_and_fast_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify pregate_fast CLI flag parser and zero-alloc JSON parser."""
    from _internal.nk_hook_gate import pregate_fast as pf

    def _no_fb(_t: Any) -> Any:
        raise AssertionError("unexpected fallback")

    for bad_args in (["--unknown-flag"], ["--help"], ["-h"], ["--event"], ["write-gate", "stop-evidence"], ["--target", "--help"]):
        with pytest.raises(SystemExit):
            pf._parse_hook_cli_args(bad_args)
    with pytest.raises(ValueError):
        pf._fast_json_parse_val("{1:2}", 0, 5, lambda s, i, _t: ("x", i + 2))
    with monkeypatch.context() as mp:
        mp.setattr(pf, "_argparse_fallback_help", _no_fb)
        ns = pf._parse_hook_cli_args(["--event", "PreToolUse", "write-gate", "--target=a.py", "--shadow"])
    assert (ns.subcommand, ns.event, ns.target, ns.shadow) == ("write-gate", "PreToolUse", "a.py", True)
    assert pf._fast_json_parse_arr("[]", 0, 2, lambda *_a: ("", 0)) == ([], 2)
    for txt, exp in (
        ("{}", {}),
        ("[]", None),
        ("123", None),
        ('"str"', None),
        ("[1]", None),
        ('{"a": [1, 2], "b": true, "c": null}', {"a": [1, 2], "b": True, "c": None}),
    ):
        assert pf._try_fast_json_dict(txt) == exp
    assert pf._try_fast_json_dict('{"s":"hi\\n","n":-1e2}') == {"s": "hi\n", "n": -100.0}
    for bad in ('{"a"}', '{"a":1,}', '[1 2]', '{"a": 1 2}'):
        assert pf._try_fast_json_dict(bad) is pf._FAST_JSON_ERR
    assert pf._pregate_parse_payload(' {"a": [1, -2.5, true, false, null]} ') == {"a": [1, -2.5, True, False, None]}
    assert list(map(pf._pregate_parse_payload, ('{"a": 1} trailing', "[1, 2]", "{bad", '{"a": 1, "b": []}'))) == [None, None, None, {"a": 1, "b": []}]
    assert list(map(pf._pregate_parse_payload, ('{"a": 1', '{"a": 01}', '{"a": 1.}', "\x0b{}", '{"a": 0, "b": -1.5e+2}'))) == [None, None, None, None, {"a": 0, "b": -150.0}]


def test_g2_fast_pf_ro_payload_path_safety_and_stdin(
    stop_se_ro_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify pregate_fast RO eligibility, path safety, and stdin restore."""
    hg = load_nk_script_module("nk_hook_gate")
    from _internal.nk_hook_gate import pregate_fast as pf

    repo, _, hooks_d, _, _, _ = stop_se_ro_ws
    ns_pg = hg._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--native-contract", "--project-root", str(WORKSPACE_ROOT)])
    ro_stdin = json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/nk_hook_gate.py"}})
    env_pg = str(tmp_path / "env_pg")
    tp_low = os.path.realpath(env_pg).replace("\\", "/").lower().rstrip("/")
    env_fake = FakeHostEnv({"LOCALAPPDATA": env_pg, "TEMP": env_pg, "NK_HOOKS_TEMP_DIR": str(hooks_d)})
    if not pf._pregate_has_sensitive_text(str(WORKSPACE_ROOT), env=env_fake):
        with contextlib.redirect_stdout(io.StringIO()) as b_ro:
            assert hg._try_pregate_ro_allow(ns_pg, stdin_text=ro_stdin, env=env_fake) == 0
        assert json.loads(b_ro.getvalue())["decision"] == "allow"
        assert pf._pregate_resolve_ws(SimpleNamespace(project_root=None), {"projectRoot": str(WORKSPACE_ROOT)}, env={}) is not None
        assert pf._pregate_allow_payload(SimpleNamespace(project_root=str(WORKSPACE_ROOT)), {"tool_name": "read_file", "tool_input": {"path": "scripts/a.py"}}, env={}) is True
        assert pf._pregate_is_safe_path(str(WORKSPACE_ROOT), str(WORKSPACE_ROOT), os.path.normcase(os.path.realpath(str(WORKSPACE_ROOT))), env={}) is True
    assert list(map(lambda e: pf._pregate_cli_eligible(ns_pg, env=e), (env_fake, FakeHostEnv({"NK_HOOK_DEBUG": "1"})))) == [True, False]
    assert (pf._pregate_is_reparse(str(repo)), pf._pregate_is_reparse(str(tmp_path / "no_rep_pf"))) == (False, False)
    assert list(map(lambda p: pf._pregate_hits_env_prefix(p, env=env_fake), (tp_low, "z:/unrelated/safe.py"))) == [True, False]
    assert pf._pregate_hits_env_prefix(os.path.realpath(str(tmp_path)).replace("\\", "/").lower() + "/a.py", env={"HOME": str(tmp_path)}) is True
    from _internal.nk_hook_gate import pregate_stop as ps
    (tmp_path / "la_q" / "nk_hub" / "queues").mkdir(parents=True)
    (tmp_path / "la_q" / "nk_hub" / "queues" / "q1.json").write_text("{}", encoding="utf-8")
    repo_h12 = hashlib.sha256(os.path.realpath(str(repo)).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
    scoped_no = ps._stop_has_pending_queue_or_tp("cid_q", False, "NO_TOOL_CALL", False, True, {}, hdir=str(tmp_path), env={"LOCALAPPDATA": str(tmp_path / "la_q")}, project_root=str(repo))
    (tmp_path / "la_q" / "nk_hub" / "queues" / repo_h12).mkdir(parents=True)
    (tmp_path / "la_q" / "nk_hub" / "queues" / repo_h12 / "q.json").write_text("{}", encoding="utf-8")
    scoped_yes = ps._has_pending_queue_or_deferred("cid_q", str(tmp_path), {"LOCALAPPDATA": str(tmp_path / "la_q")}, project_root=str(repo))
    assert all((not scoped_no, scoped_yes))


def test_g2_fast_pf_path_safety_and_stdin(
    stop_se_ro_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify pregate_fast path normalization, RO args safety, and stdin restore."""
    from _internal.nk_hook_gate import pregate_fast as pf

    repo = stop_se_ro_ws[0]
    tmp_nc = os.path.normcase(os.path.realpath(str(tmp_path)))
    assert (pf._pregate_has_sensitive_text("local/nk_hub/k.key", env={}), pf._pregate_has_sensitive_text("nk_hub/scripts/a.py", check_nk_hub=True, env={}), len(pf._active_sensitive_markers()) > 0) == (True, True, True)
    assert list(map(lambda s: pf._pregate_normalize_raw_path(s, env={}), ("a\x00b", "C:/a.py:ads", '"scripts/a.py"'))) == [None, None, "scripts/a.py"]
    out_pf_p = "C:/outside_pf/a.py" if sys.platform == "win32" else "/outside_pf/a.py"
    assert list(map(lambda p: pf._pregate_is_safe_path(p, str(tmp_path), tmp_nc, env={}), (out_pf_p, "scripts/a.py"))) == [False, True]
    assert (pf._pregate_extract_ro_args({"tool_name": "write_file", "tool_input": {"path": "a"}}), pf._pregate_extract_ro_args({"toolCall": {"name": "read_file", "arguments": {"path": "a.py"}}})[0]) == (None, "read_file")
    assert list(map(lambda a: pf._pregate_filter_or_null_unsafe(a, env={}), ({"path": "a\x00b"}, {"Query": "~/.gemini/"}))) == [True, True]
    assert list(map(lambda a: pf._pregate_ro_args_clean(a, env={}), ({"CommandLine": "dir"}, {"path": "scripts/a.py"}))) == [False, True]
    assert list(map(lambda a: pf._pregate_allow_payload(SimpleNamespace(project_root=str(a[0])), a[1], env={}), ((tmp_path, {"tool_name": "write_file"}), (tmp_path, {"tool_name": "read_file", "tool_input": {"CommandLine": "dir"}}), (tmp_path / "no_pf_ws", {"tool_name": "read_file", "tool_input": {"path": "a.py"}})))) == [False, False, False]
    assert list(map(lambda a: pf._try_pregate_ro_allow(a[0], **a[1]), ((SimpleNamespace(subcommand="probe"), {"env": {}}), (SimpleNamespace(subcommand="write-gate", event="PreToolUse", shadow=False, target="", command="", content="", project_root=str(WORKSPACE_ROOT), native_contract=True), {"stdin_text": '{"tool_name":"write_file"}', "env": {}})))) == [None, None]
    (tmp_path / "pf_hw" / "NK_Hub" / "scripts").mkdir(parents=True)
    for fn, args, exp in (
        (pf._pregate_resolve_ws, (SimpleNamespace(project_root=str(tmp_path / "no_dir_pf")), {}, {}), None),
        (lambda: isinstance(pf._resolve_prod_scripts_dir(), str), (), True),
        (pf._strip_verified_hub_repo_rel, ("other/a.py", str(repo)), "other/a.py"),
        (pf._strip_verified_hub_repo_rel, ("nk_hub/scripts/a.py", "C:/u/AppData/Local"), "nk_hub/scripts/a.py"),
        (pf._pregate_has_ancestor_reparse, (str(repo / "scripts"), os.path.normcase(os.path.realpath(str(repo)))), False),
        (pf._strip_verified_hub_repo_rel, ("nk_hub/scripts/a.py", str(tmp_path / "pf_hw")), "scripts/a.py"),
    ):
        assert fn(*args) == exp
    orig_stdin = sys.stdin
    try:
        pf._pregate_restore_stdin("abc")
        assert sys.stdin.read() == "abc"
    finally:
        sys.stdin = orig_stdin


def test_g2_fast_ps_stop_bool_z0_and_idle_ckpt(
    stop_se_ro_ws: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path,
) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify pregate_stop bool, Z0 zone, queue checks, and idle checkpoint skip."""
    from _internal.nk_hook_gate import pregate_fast as pf, pregate_stop as ps

    repo, _, hooks_d, _, tp_se, _ = stop_se_ro_ws
    ns_pg = pf._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--native-contract", "--project-root", str(WORKSPACE_ROOT)])
    ns_stop = pf._parse_hook_cli_args(["stop-evidence", "--event=Stop", "--native-contract", "--conversation-id=cid_ps1"])
    env_pg = str(tmp_path / "env_ps")
    env_fake = FakeHostEnv({"LOCALAPPDATA": env_pg, "TEMP": env_pg, "NK_HOOKS_TEMP_DIR": str(hooks_d)})
    assert list(map(lambda p: ps._parse_stop_bool(p[0], default=p[1]), ((None, True), (True, False), (False, True), ("true", False), ("1", False), ("yes", False)))) == [True, True, False, True, True, True]
    assert list(map(lambda p: ps._parse_stop_bool(p[0], default=p[1]), (("false", True), ("0", True), ("off", True), ("", True), ("maybe", False), (2, False)))) == [False, False, False, False, False, True]
    assert list(map(lambda p: ps._parse_stop_bool(p[0], default=p[1]), ((0, True), (1.5, True), (object(), False)))) == [False, True, False]
    for fg, exp in (({"is_z3": True, "compaction_epoch": 1}, (False, -1)), ({"compaction_epoch": True}, (False, -1)), ({"compaction_epoch": -1}, (False, -1)), ({"compaction_epoch": 2, "z2_pre_epoch": 2}, (False, -1)), ({"compaction_epoch": 2, "last_actual_tokens": 300_000}, (False, -1)), ({"compaction_epoch": 2, "steps": 200}, (False, -1))):
        assert ps._is_fastguard_z0(fg) == exp
    assert list(map(lambda p: ps._stop_is_early_allow(*p), (("ERROR", False), ("RUNNING", True)))) == [True, True]
    assert [ps._pregate_stop_cid(ns_stop, {}), ps._pregate_stop_cid(SimpleNamespace(conversation_id=None), {})[1]] == [("cid_ps1", False), True]
    (tmp_path / "la_q" / "nk_hub" / "queues").mkdir(parents=True)
    (tmp_path / "la_q" / "nk_hub" / "queues" / "q1.json").write_text("{}", encoding="utf-8")
    for args, kw, exp in (
        (("cid_ok", False, "RUNNING", False, False, {}), {"env": FakeHostEnv({"NK_AUTONOMOUS_QUEUE_PATH": "q.json"})}, True),
        (("cid_t", False, "NO_TOOL_CALL", False, True, {"transcript_path": str(tmp_path / "t.jsonl")}), {"env": env_fake}, True),
        (("default_x", True, "NO_TOOL_CALL", False, True, {}), {"env": {"LOCALAPPDATA": str(tmp_path)}}, False),
        (("cid_q", False, "NO_TOOL_CALL", False, True, {}), {"hdir": str(tmp_path), "env": {"LOCALAPPDATA": str(tmp_path / "la_q")}}, True),
    ):
        assert ps._stop_has_pending_queue_or_tp(*args, **kw) is exp
    (hooks_d / "fastguard_cid_z0.json").write_text(json.dumps({"compaction_epoch": 1, "last_actual_tokens": 100, "steps": 2}), encoding="utf-8")
    st_tp = os.lstat(str(tp_se))
    (hooks_d / "stop_ckpt_cid_z0.json").write_text(json.dumps({"epoch": 1, "size": st_tp.st_size, "mtime_ns": st_tp.st_mtime_ns}), encoding="utf-8")
    assert list(map(lambda a: ps._can_skip_idle_ckpt(*a), (("cid_none", str(tp_se), str(hooks_d)), ("", "x", ""), ("cid_no", str(tmp_path / "miss_ps.jsonl"), str(tmp_path)), ("cid_z0", str(tp_se), str(hooks_d))))) == [False, False, False, True]
    assert list(map(ps._dir_has_any_entry, (str(tmp_path / "no_qdir"), str(repo)))) == [False, True]
    assert all((ps._read_json_dict_fast(str(tmp_path / "no_j.json")) is None, ps._strip_stop_code_spans("`PASSED` > CONVERGED_OPTIMAL ok") == "`PASSED` > CONVERGED_OPTIMAL ok", ps._stop_extract_msg({"message": "hi"}) == "hi", list(map(lambda x: ps._pos_stop_int(x, 7), (True, False, 0, 1, -5, "bad"))) == [7, 7, 7, 1, 7, 7]))
    for fn, args, kw, exp in (
        (ps._is_fastguard_z0, ({"compaction_epoch": 2, "last_actual_tokens": 1000, "steps": 5},), {}, (True, 2)),
        (ps._try_pregate_stop_fast, (ns_pg,), {}, None),
        (ps._stop_extract_meta, ({"terminationReason": "NO_TOOL_CALL", "fullyIdle": "false"},), {}, ("NO_TOOL_CALL", False, False)),
        (ps._stop_needs_slow_path, ("cid_ps1", False, "NO_TOOL_CALL", False, True, {"content": "done"}), {"hdir": str(hooks_d), "env": env_fake}, False),
        (ps._stop_needs_slow_path, ("cid_ps_w", False, "NO_TOOL_CALL", False, True, {"content": "100% PASSED!"}), {"hdir": str(tmp_path), "env": env_fake}, True),
        (ps._try_pregate_stop_fast, (SimpleNamespace(subcommand="stop-evidence", event="Stop", shadow=False, native_contract=True, conversation_id="cid_ps_w"),), {"env": {"NK_HOOK_DEBUG": "1"}}, None),
    ):
        assert fn(*args, **kw) == exp
    with contextlib.redirect_stdout(io.StringIO()):
        assert ps._emit_stop_allow(True) == 0


def test_g2_fast_hg_inline_ro_and_pkg_helpers(tmp_path: Path) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify nk_hook_gate inline RO flags, leaf classification, and paths."""
    import _internal.nk_hook_gate as hg_init
    hg = load_nk_script_module("nk_hook_gate")

    with pytest.raises(AttributeError):
        getattr(hg, "_NONEXISTENT_HG_ATTR_XYZ")
    for toks, exp in ((["--native-contract", "--event=PreToolUse", "--project-root", "C:/ws"], (True, "PreToolUse", "C:/ws")), (["--shadow", "--event=PreToolUse"], None), (["--event=PostToolUse"], None), (["--event", "PreToolUse", "--project-root=C:/ws2"], (False, "PreToolUse", "C:/ws2")), (["--event", "PreToolUse", "--project-root", "C:/ws"], (False, "PreToolUse", "C:/ws"))):
        assert hg._parse_flag_value(toks, {"--event": "event", "--project-root": "project_root"}) == exp
    for pay, exp in (({"tool_name": "read_file", "tool_input": {"path": "scripts/a.py"}}, {"path": "scripts/a.py"}), ({"tool_name": "read_file", "tool_input": {"CommandLine": "dir"}}, None), ({"tool_name": "read_file", "tool_input": {"path": "a\x00b"}}, None), ({"tool_name": "write_file", "tool_input": {"path": "scripts/a.py"}}, None), ({"toolCall": {"name": "list_dir", "arguments": {"DirectoryPath": "scripts"}}}, {"DirectoryPath": "scripts"})):
        assert hg._extract_inline_ro_args(pay) == exp
    ws_norm = os.path.normpath(os.path.abspath(str(WORKSPACE_ROOT)))
    ws_real_nc = os.path.normcase(os.path.realpath(ws_norm))
    assert (hg._inline_safe_ws(str(WORKSPACE_ROOT), {}) is None) is hg._inline_hits_d4(ws_norm)
    assert hg._inline_safe_ws(str(tmp_path), {}) is None
    assert list(map(lambda p: hg._inline_safe_ro_path(p, ws_norm, ws_real_nc), ("scripts/nk_hook_gate.py", ".env"))) == [True, False]
    assert list(map(hg._pregate_normalize_raw_path, ("a\x00b", "scripts/pkg/a.py"))) == [None, "scripts/pkg/a.py"]
    assert list(map(hg._inline_hits_d4, (".env", "scripts/a.py"))) == [True, False]
    assert list(map(lambda a: hg._inline_ro_payload_valid(*a), (("{bad", None), ("[]", None), (json.dumps({"tool_name": "read_file", "tool_input": {"path": str(tmp_path / "out.py")}}), str(tmp_path))))) == [False, False, False]
    assert list(map(hg._try_inline_ro_only, (["write-gate", "--ro-only", "--help"], ["write-gate"]))) == [None, None]
    assert (hg._try_inline_entrypoint(["write-gate"]), hg._parse_preinv_idle_flags(["pre-invocation", "--conversation-id", "cid_1", "--event=PreInvocation"])) == (None, ("cid_1", None, "PreInvocation"))
    assert list(map(hg._is_valid_inline_cid, ("cid_1", "../bad"))) == [True, False]
    assert hg._should_idle_exit_preinv("{}", None, None, "PreInvocation") is True
    assert list(map(lambda a: hg._strip_verified_hub_repo_rel(*a), (("other/a.py", ws_norm), ("nk_hub/scripts/a.py", str(tmp_path / "no_hub"))))) == ["other/a.py", "nk_hub/scripts/a.py"]


def test_g2_fast_hg_pkg_leaf_and_gemini_helpers(tmp_path: Path) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify nk_hook_gate package leaf detection, script roots, and Gemini RO helpers."""
    import _internal.nk_hook_gate as hg_init

    custom_f = tmp_path / "cust" / "scripts" / "sub" / "a.py"
    custom_f.parent.mkdir(parents=True)
    custom_f.write_text("x = 1\n", encoding="utf-8")
    for tname, exp in (("read_file", True), ("list_dir", True), ("grep_search", True), ("invoke_subagent", True), ("write_to_file", False), ("run_command", False)):
        assert hg_init.is_known_ro_or_delegation_tool(tname) is exp
    assert list(map(hg_init.is_known_ro_or_delegation_tool, (123, "post_message", "read_file"))) == [False, False, True]
    assert list(map(hg_init._has_ps_posix_dquote_hazard, ('echo \\"a;rm -rf /\\"', "echo 'safe'", 'echo "a\\"b; rm"'))) == [True, False, True]
    assert hg_init._view_has_unbalanced_quotes('echo "a\\"b; rm"') is True
    assert list(map(lambda a: hg_init._is_builtin_or_mcp_ro(*a), ((["antigravity", "mcp", "srv", "t.json"], Path("t.json")), (["other"], Path("x.json"))))) == [True, False]
    assert list(map(lambda a: hg_init._is_plugin_skill_ro(*a), ((["config", "plugins", "cf", "skills", "s", "SKILL.md"], Path("SKILL.md")), (["other"], Path("x.md"))))) == [True, False]
    assert hg_init._resolve_scripts_dir_str(str(custom_f)) == os.path.realpath(str(tmp_path / "cust" / "scripts"))
    assert list(map(lambda s: os.path.basename(hg_init._resolve_hub_root_from_scripts(s)), ("/r/.staging/scripts", "/r/.staging/lanes/l1/scripts"))) == ["r", "r"]
    for d, kw, exp in (
        ({"is_subagent": True}, {}, True),
        ({"subagent_id": "s1"}, {}, True),
        ({"domain_id": "DOM-03"}, {}, True),
        ({"name": "nk-builder"}, {"in_role_container": True}, True),
    ):
        assert hg_init._dict_indicates_leaf_subagent(d, **kw) is exp
    assert list(map(hg_init._has_leaf_marker_in_dict, ({"is_subagent": True}, {"subagent": "NK-Builder-Agent"}, {"subagent": "orchestrator"}))) == [True, True, False]
    assert list(map(hg_init._matches_leaf_name_str, (123, "nk-builder-agent"))) == [False, True]
    assert list(map(hg_init.is_leaf_subagent_payload, ("not_dict", {"context": {"caller": {"is_subagent": True}}}))) == [False, True]
    assert len(hg_init._collect_nested_scopes({"context": {"caller": {"is_subagent": True}}})) == 3
    for fn, args, exp in (
        (hg_init._collect_nested_scopes, ({"a": 1}, 0), [({"a": 1}, False)]),
        (hg_init._extend_subpkg_path, ([], "no_such_pkg"), []),
        (hg_init.resolve_lazy_export, ("CommandContext",), "_internal.nk_hook_gate"),
        (lambda: "CommandContext" in hg_init.get_lazy_export_map(), (), True),
        (hg_init._norm_py_verb, ('"C:\\Py\\python3.exe"',), "python3"),
        (hg_init._consume_py_c_flag, (["-Bc", "x=1"], 0, [], set()), True),
    ):
        assert fn(*args) == exp
    for fn, args, exp in (
        (hg_init.extract_python_inline_c_payloads, ([],), ([], set())),
        (hg_init.is_ro_gemini_allowlisted_str, ("C:/u/.gemini/../x",), False),
        (hg_init._is_brain_subpath_allowed, (["antigravity", "brain", "cid_1", "p.md"], True, "default_1"), False),
        (hg_init.is_allowed_gemini_ro_cand, (["config", "plugins", "cf", "skills", "cf", "SKILL.md"], True, "c1", True, Path("C:/u/.gemini/config/plugins/cf/skills/cf/SKILL.md")), True),
        (hg_init._has_exempt_before_hub, (("nk_mission_hub", "x"),), False),
        (hg_init.is_protected_temp_runtime_dir, (Path(tempfile.gettempdir()) / "nk_parallel" / "a", ("nk_parallel", "a")), True),
    ):
        assert fn(*args) == exp


def test_g2_fast_iaf_session_cache_win32_read_retry_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-023][C-024][C-025] Verify SessionStart cache WinError=32 retry, fail-closed non-retryable OSError/corrupt JSON, and per-key mutex."""
    from _internal.nk_common import commit_train_store as cts
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, json_io as jio

    repo = _make_g2_repo(tmp_path, "repo_cache_retry")
    hooks_retry_dir = tmp_path / "hooks_retry"
    hooks_retry_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_retry_dir))
    key_a = tmp_path / "keys_a" / "hmac.key"
    key_b = tmp_path / "keys_b" / "hmac.key"
    res_a = cts.ensure_commit_train_hmac_key(key_a)
    res_b = cts.ensure_commit_train_hmac_key(key_b)
    sn1, hit1 = iaf.compute_or_load_session_start_snapshot(repo, lambda: {"x": 1}, key_path=key_a, now_ts=1000.0)
    cache_file = jio._get_hooks_temp_dir() / f"session_start_cache_{iaf.repo_path_hash12(repo)}.json"
    orig_read_text = Path.read_text
    orig_sleep = iaf.time.sleep
    calls: List[int] = []

    def _flaky_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == cache_file:
            calls.append(1)
            if len(calls) <= 6:
                err = PermissionError(13, "sharing violation", str(self))
                err.winerror = 32  # type: ignore[attr-defined]
                raise err
            for real_delay in (0.01, 0.02, 0.02, 0.02, 0.02):
                try:
                    return orig_read_text(self, *args, **kwargs)
                except OSError as real_exc:
                    if getattr(real_exc, "winerror", None) not in iaf._RETRY_WINERRORS:
                        raise
                    orig_sleep(real_delay)
        return orig_read_text(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "read_text", _flaky_read_text)
        mp.setattr(iaf.time, "sleep", lambda _d: None)
        sn2, hit2 = iaf.compute_or_load_session_start_snapshot(repo, lambda: {"x": 2}, key_path=key_a, now_ts=1005.0)
    assert (res_a != res_b, res_a.is_file(), res_b.is_file()) == (True, True, True)
    assert (hit1, hit2, sn1["x"], sn2["x"], len(calls) == 7) == (False, True, 1, 1, True)

    key_bytes = res_a.read_bytes().strip()
    live_state = iaf._read_live_cache_anchor(repo)
    non_retry_calls: List[int] = []

    def _non_retry_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == cache_file:
            non_retry_calls.append(1)
            err = OSError(2, "no such file", str(self))
            err.winerror = 2  # type: ignore[attr-defined]
            raise err
        return orig_read_text(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "read_text", _non_retry_read_text)
        miss_os = iaf._try_load_cached_snapshot(cache_file, key_bytes, 300.0, 1005.0, live_state)
    raw_ok = iaf._read_text_win32_retry(cache_file)
    cache_file.write_text("{corrupt", encoding="utf-8")
    miss_json = iaf._try_load_cached_snapshot(cache_file, key_bytes, 300.0, 1005.0, live_state)
    CACHE_OK = miss_json
    assert (miss_os, len(non_retry_calls), CACHE_OK, "snapshot" in raw_ok) == (None, 1, None, True)



def test_g2_fast_posix_flock_and_batch_mutex_busy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026] Copre _is_posix_flock_held, is_posix_batch_mutex_busy e _is_batch_mutex_busy Linux."""
    from _internal.nk_common import nvme_storage_guards as nsg
    from _internal.nk_hook_gate import pre_invocation_anchors as pia

    lp = tmp_path / "batch.lock"
    lp.write_text("x", encoding="utf-8")

    def _raise_busy(*_a: Any) -> None:
        raise OSError("busy")

    fake_ok = SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_a: None)
    fake_busy = SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=_raise_busy)
    assert (pia._is_posix_flock_held(str(lp), None), pia._is_posix_flock_held(str(tmp_path / "miss.lock"), fake_ok)) == (False, False)
    assert (pia._is_posix_flock_held(str(lp), fake_ok), pia._is_posix_flock_held(str(lp), fake_busy)) == (False, True)
    closed_fds: List[int] = []
    with monkeypatch.context() as mp:
        mp.setattr(pia.os, "open", lambda *_a: 0)
        mp.setattr(pia.os, "close", lambda fd: closed_fds.append(fd))
        fd0_held = pia._is_posix_flock_held(str(lp), fake_ok)
        mp.setattr(pia.os, "open", _raise_busy)
        open_err_held = pia._is_posix_flock_held(str(lp), fake_ok)
    assert (fd0_held, open_err_held, closed_fds) == (False, True, [0])

    lp_key = nsg.prepare_posix_lock_path(f"Local\\NK_RepoBatchLock_{nsg.repo_path_hash(tmp_path, chars=16)}")
    with monkeypatch.context() as mp:
        mp.setattr(pia.sys, "platform", "linux")
        mp.setitem(nsg._POSIX_LOCKS, lp_key, (1, 1, 1))
        busy_in = (pia.is_posix_batch_mutex_busy([tmp_path]), pia._is_batch_mutex_busy([str(tmp_path)]))
    nsg._POSIX_LOCKS.pop(lp_key, None)
    with monkeypatch.context() as mp:
        mp.setattr(pia.sys, "platform", "linux")
        idle_out = (pia.is_posix_batch_mutex_busy([tmp_path]), pia._is_batch_mutex_busy([str(tmp_path)]))
    assert (busy_in, idle_out) == ((True, True), (False, False))
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, json_io as jio

    edge_r = _make_g2_repo(tmp_path, "iaf_edge_r")
    iaf._handle_integrity("e_d3", edge_r, True, False)
    e3_p = jio._get_hooks_temp_dir() / "e_d3_integrity.json"
    e3_p.write_text(json.dumps({**json.loads(e3_p.read_text(encoding="utf-8")), "oracle_lock_sha256": "0" * 64}), encoding="utf-8")
    e3_res, _ = iaf._handle_integrity("e_d3", edge_r, False, True)
    iaf._handle_integrity("e_d2", edge_r, True, False)
    (edge_r / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- tampered\n", encoding="utf-8")
    e2_res, _ = iaf._handle_integrity("e_d2", edge_r, False, True)
    for got, exp in ((iaf._handle_integrity("e_both", edge_r, True, True)[0]["status"], "UNINITIALIZED"), ((e3_res["status"], "oracle_lock.json" in " ".join(e3_res["violations"])), ("VIOLATION", True)), ((e2_res["status"], "Destructive overwrite" in " ".join(e2_res["violations"])), ("VIOLATION", True))):
        assert got == exp


def _probe_stop_err5_busy(se: Any, monkeypatch: pytest.MonkeyPatch, clean_dir: Path) -> Tuple[bool, bool]:
    err_code = [5]

    def _open_mtx(*_a: Any) -> int:
        return 0

    def _close_h(*_a: Any) -> int:
        return 1

    fake_k32 = SimpleNamespace(OpenMutexW=_open_mtx, CloseHandle=_close_h)
    fake_ct = SimpleNamespace(
        WinDLL=lambda *_a, **_kw: fake_k32,
        c_uint32=int, c_int=int, c_wchar_p=str, c_void_p=int,
        set_last_error=lambda _v: None,
        get_last_error=lambda: err_code[0],
    )
    with monkeypatch.context() as mp:
        mp.setattr(se.sys, "platform", "win32")
        mp.setitem(sys.modules, "ctypes", fake_ct)
        err5 = se._stop_is_batch_mutex_or_wal_busy([clean_dir])
        err_code[0] = 4
        err4 = se._stop_is_batch_mutex_or_wal_busy([clean_dir])
    return err5, err4


def test_g2_fast_stop_busy_pipe_and_vault_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026][C-083] Copre stop_evidence POSIX busy/WAL, _is_win_pipe_empty e cli_dispatch XDG prefixes."""
    from _internal.nk_hook_gate import cli_dispatch as cd, json_io as jio, pregate_stop as ps, stop_evidence as se

    assert se._stop_is_batch_mutex_or_wal_busy([]) is False
    (tmp_path / ".wal").mkdir()
    b_mtx = se._stop_is_batch_mutex_or_wal_busy([tmp_path], platform_name="linux", posix_busy_fn=lambda _r: True)
    b_no_wal = se._stop_is_batch_mutex_or_wal_busy([tmp_path], platform_name="linux", posix_busy_fn=lambda _r: False)
    (tmp_path / ".wal" / "active.wal").write_text("w", encoding="utf-8")
    b_wal = se._stop_is_batch_mutex_or_wal_busy([tmp_path], platform_name="linux", posix_busy_fn=lambda _r: False)
    pipe_lin = jio._is_win_pipe_empty(0, platform_name="linux")
    assert (b_mtx, b_no_wal, b_wal, pipe_lin) == (True, False, True, False)

    xdg_dir = tmp_path / "xdg_v"
    xdg_dir.mkdir()
    clean_se = tmp_path / "clean_se_err5"
    clean_se.mkdir()
    empty_pfx = cd._env_vault_prefixes("XDG_DATA_HOME", env={})
    env_v = {"XDG_DATA_HOME": str(xdg_dir), "LOCALAPPDATA": str(xdg_dir)}
    set_pfx = cd._env_vault_prefixes("XDG_DATA_HOME", env=env_v)
    exact_dirs = cd._ro_exact_dirs(env=env_v)
    norm_xdg = os.path.realpath(str(xdg_dir)).replace("\\", "/").lower().rstrip("/")
    assert (empty_pfx, len(set_pfx), norm_xdg in exact_dirs, len(exact_dirs) == len(set(exact_dirs))) == ((), 3, True, True)
    assert _probe_stop_err5_busy(se, monkeypatch, clean_se) == (True, False)
    assert (
        ps._resolve_queue_home_and_la({}),
        ps._resolve_queue_home_and_la({"HOME": "/u/demo"}),
        ps._resolve_repo_h12(None),
        ps._resolve_repo_h12("  "),
    ) == (("", ""), ("/u/demo", os.path.join("/u/demo", "AppData", "Local")), "", "")


@pytest.mark.fast
def test_opt_tail_o6_o8_o9_git_inline_split_and_alias_depth(tmp_path: Path) -> None:
    """[C-075][C-076] Verifica O6 git -e/inline fail-closed, O8 split write_gate_targets e O9 symtab iterativo."""
    import ast
    import importlib.util
    import _internal.nk_hook_gate as nhg
    from _internal.nk_hook_gate import ast_alias_guard as aag, turbo_policy_guard as tpg, write_gate as wgm, write_gate_targets as wgt

    assert (
        tpg._is_blocked_git_config_sub([], {"-e"}),
        tpg._is_blocked_git_config_sub([], {"--edit"}),
        tpg._is_blocked_git_config_sub([], {"-le"}),
        tpg._is_blocked_git_config_sub([], {"-l"}),
    ) == (True, True, True, False)
    assert wgm._classify_non_redirection_write_targets is wgt._classify_non_redirection_write_targets
    assert wgm._extract_candidate_write_targets is wgt._extract_candidate_write_targets
    dev_den = wgm._check_direct_write_preconditions(tmp_path / "x.py", tmp_path, "", False, raw_target=r"\\.\PhysicalDrive0")
    assert dev_den is not None and dev_den["decision"] == "deny"
    symtab = {f"v{i}": [ast.Name(id=f"v{i+1}", ctx=ast.Load())] for i in range(500)}
    assert (
        aag._expr_references_alias(ast.Name(id="v0", ctx=ast.Load()), symtab, {"os"}, set()),
        aag.symtab_binds_mut_fn("v0", symtab, {"os"}, {"shutil"}, ("unlink",), ("rmtree",), set()),
        aag.symtab_binds_open_fn(ast.Name(id="v0", ctx=ast.Load()), symtab, {"io"}, {"open"}),
    ) == (True, True, True)
    gate_script = Path(nhg.__file__).resolve().parents[2] / "nk_hook_gate.py"
    spec = importlib.util.spec_from_file_location("_nk_hook_gate_opt_o6", gate_script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._inline_has_ancestor_reparse("C:/other/a.py", "c:/workspace_very_long_root_name") is True
    assert mod._inline_extract_lane_id("C:/\u0130/.staging/lanes/lane_uni/a.py") == "lane_uni"


@pytest.mark.fast
def test_opt_tail_o9_ast_alias_guard_path_walk_mutants() -> None:
    """[C-022] Uccide mutanti su _enqueue_path_bound, _step_path_like_node e _walk_path_like_receiver."""
    import ast
    from _internal.nk_hook_gate import ast_alias_guard as aag

    sym = {
        "f_str": [ast.parse("f'{a}'", mode="eval").body],
        "c_other": [ast.parse("foo('x')", mode="eval").body],
        "p_div": [ast.parse("a / b", mode="eval").body],
        "p_add": [ast.parse("a + b", mode="eval").body],
        "p_call": [ast.parse("Path('x')", mode="eval").body],
        "loop_v": [ast.Name(id="loop_v", ctx=ast.Load())],
    }
    assert (
        aag._is_path_like_receiver(ast.Name(id="f_str", ctx=ast.Load()), sym, {"path"}, set()),
        aag._is_path_like_receiver(ast.Name(id="c_other", ctx=ast.Load()), sym, {"path"}, set()),
        aag._is_path_like_receiver(ast.Name(id="p_div", ctx=ast.Load()), sym, {"path"}, set()),
        aag._is_path_like_receiver(ast.Name(id="p_add", ctx=ast.Load()), sym, {"path"}, set()),
        aag._is_path_like_receiver(ast.Name(id="p_call", ctx=ast.Load()), sym, {"path"}, set()),
        aag._is_path_like_receiver(ast.Name(id="loop_v", ctx=ast.Load()), sym, {"path"}, set()),
    ) == (False, False, True, False, True, False)
    assert (
        aag._is_path_like_receiver(ast.parse("pathlib.Path", mode="eval").body, {}, {"path"}, set()),
        aag._is_path_like_receiver(ast.parse("p.name", mode="eval").body, {}, {"path"}, set()),
    ) == (True, False)
    deep = {f"c{i}": [ast.Name(id=f"c{i+1}", ctx=ast.Load())] for i in range(200)}
    wide = {"w0": [ast.Tuple(elts=[ast.Name(id=f"n{i}", ctx=ast.Load()) for i in range(300)], ctx=ast.Load())]}
    assert aag._is_path_like_receiver(ast.Name(id="c0", ctx=ast.Load()), deep, {"path"}, set()) is True
    assert aag._is_path_like_receiver(ast.Name(id="w0", ctx=ast.Load()), wide, {"path"}, set()) is True


@pytest.mark.fast
def test_opt_tail_o8_write_gate_targets_and_git_val_flag_mutants(tmp_path: Path) -> None:
    """[C-075][C-076] Uccide mutanti residui su write_gate e turbo_policy_guard."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg, write_gate as wgm

    assert tpg._is_blocked_git_config_sub(["-f", "custom.cfg", "user.name", "evil"], {"-f"}) is True
    assert tpg._is_blocked_git_config_sub(["-f", "custom.cfg", "user.name"], {"-f"}) is False
    la_base = Path(next(filter(None, (os.environ.get("LOCALAPPDATA", "").strip(), tmp_path / ".local" / "share"))))
    la_den = wgm._check_direct_write_preconditions(la_base / "nk_hub" / "secret.key", tmp_path, "", False)
    posix_den = wgm._check_direct_write_preconditions(tmp_path / ".local" / "share" / "nk_hub" / "secret.key", tmp_path, "", False)
    assert la_den is not None and la_den.get("reason_code") == "PROTECTED_LOCALAPPDATA_NK_STATE"
    assert posix_den is not None and posix_den.get("reason_code") == "PROTECTED_LOCALAPPDATA_NK_STATE"
    cab = tmp_path / "cab_mut_o8"
    (cab / "state").mkdir(parents=True)
    (cab / ".cabina_control_plane").write_text("1", encoding="utf-8")
    cab_den = wgm._check_direct_write_preconditions(cab / "cabina.py", cab, "", False)
    assert cab_den is not None and cab_den.get("reason_code") == "CABINA_CONTROL_PLANE_RO"
    assert wgm._check_direct_write_preconditions(cab / "state" / "ok.md", cab, "", False) is None


@pytest.mark.fast
def test_opt_tail_o8_write_gate_targets_helpers_mutants() -> None:
    """[C-076] Uccide mutanti residui sugli helper di write_gate_targets."""
    from _internal.nk_hook_gate import write_gate_targets as wgt

    assert (wgt._is_path_flag_name("path"), wgt._is_path_flag_name("destinationp"), wgt._is_path_flag_name("zzzz")) == (True, True, False)
    assert (wgt._is_bare_write_target("foo", True), wgt._is_bare_write_target("-flag", True)) == (True, False)
    st1, out1 = [False, False, 0, False], []
    ok_kv = wgt._handle_non_inline_flag("-Path:a.txt", False, False, st1, out1.append)
    st2, out2 = [False, True, 0, False], []
    wgt._step_non_inline_tok("b.txt", False, "sc", False, st2, out2.append)
    assert (ok_kv, st1[2], out1, st2[1], st2[2], out2) == (True, 1, ["a.txt"], False, 1, ["b.txt"])


@pytest.mark.fast
def test_opt_tail_o6_inline_reparse_and_lane_segs_mutants(tmp_path: Path) -> None:
    """[C-026] Uccide mutanti residui su _inline_has_ancestor_reparse e _extract_lane_id_segs."""
    import importlib.util
    import _internal.nk_hook_gate as nhg

    gate_script = Path(nhg.__file__).resolve().parents[2] / "nk_hook_gate.py"
    spec = importlib.util.spec_from_file_location("_nk_hook_gate_opt_o6_mut", gate_script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ws, ext = tmp_path / "ws_o6", tmp_path / "ext_o6"
    (ws / "sub").mkdir(parents=True)
    ext.mkdir()
    lnk = ws / "junc_o6"
    ws_nc = os.path.normcase(os.path.realpath(str(ws)))
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(ext), str(lnk))
    else:
        os.symlink(str(ext), str(lnk))
    try:
        assert mod._inline_has_ancestor_reparse(str(lnk / "a.py"), ws_nc) is True
        assert mod._inline_has_ancestor_reparse(str(ws / "sub" / "a.py"), ws_nc) is False
    finally:
        os.rmdir(str(lnk)) if os.name == "nt" else os.unlink(str(lnk))
    assert (
        mod._extract_lane_id_segs("C:/x/.staging/lanes/lane_end/file.py", "/.staging/lanes/"),
        mod._extract_lane_id_segs(".staging/lanes/lane_zero/f.py", "/.staging/lanes/"),
        mod._extract_lane_id_segs("lane_x/f.py", ""),
        mod._extract_lane_id_segs("C:/x/.staging/lanes/only_lane", "/.staging/lanes/"),
        mod._extract_lane_id_segs("a/b/c", "/.staging/lanes/"),
    ) == ("lane_end", "lane_zero", "lane_x", "", "")
