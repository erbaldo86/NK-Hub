# -*- coding: utf-8 -*-
"""Wave 5 Fast Tests: Onboarding Aliases, Bounded GC, Gov-Seal, HookGateV2 Inline/PreGate & Sovereign MCP."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from _internal.nk_common import (
    ALL_ONBOARDING_TRIGGERS,
    ONBOARDING_ALIASES,
    ONBOARDING_TRIGGERS,
)
from tests.conftest import WORKSPACE_ROOT
from tests.fakes.sovereign_fakes import FakeStdioHarness

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]


def test_onboarding_aliases_preserve_16_triggers(tmp_path: Path) -> None:
    """Verifica 16 trigger canonici, 3 alias onboarding e blocco comandi/path misti."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0
    from _internal.nk_session_bootstrap.bootstrap import NKSessionBootstrap
    from _internal.vibe_sprint_router.router_core import VibeSprintRouter

    assert len(ONBOARDING_TRIGGERS) == 16
    assert set(ONBOARDING_ALIASES) == {"nk hub", "nk_hub", "nkab"}
    assert set(ONBOARDING_ALIASES).issubset(set(ALL_ONBOARDING_TRIGGERS))

    router = VibeSprintRouter(workspace_root=tmp_path)
    for alias in ("NK Hub", "nk_hub", "NKab"):
        gate_pair = NKSessionBootstrap(workspace_root=tmp_path, prompt=alias)._resolve_onboarding_and_gate_mode()
        assert gate_pair == ("ONBOARDING_BYPASS_VERIFIED", "BYPASSED")
        env = router.build_meta_prompt_envelope(alias)
        assert env["bypassed"] is True and env["fsm_state"] == "BYPASSED"
        assert l0._is_l0_exempt_fast(alias) is True

    for blocked in ("crea modulo nkab.py", "nk hub modifica scripts/adr_engine.py"):
        gate_pair = NKSessionBootstrap(workspace_root=tmp_path, prompt=blocked)._resolve_onboarding_and_gate_mode()
        assert gate_pair == ("NONE", "CONFIRM")
        env_b = router.build_meta_prompt_envelope(blocked)
        assert env_b["bypassed"] is False and env_b["fsm_state"] == "AWAIT_CONFIRM"
        assert l0._is_l0_exempt_fast(blocked) is False


def test_onboarding_redteam_smuggling_and_no_grant(tmp_path: Path) -> None:
    """Verifica blocco smuggling shell, selettori 5/9, nessun grant su alias e zero riscrittura non-esatta."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0
    from _internal.vibe_sprint_router.router_core import VibeSprintRouter

    assert l0._is_l0_exempt_fast("nkab;id") is False
    assert l0._is_l0_exempt_fast("nkab && whoami") is False
    assert not any(map(l0._is_menu_selector, ("5", "9")))
    assert all(map(l0._is_menu_selector, ("0", "1", "2", "3", "4")))

    router = VibeSprintRouter(workspace_root=tmp_path)
    assert not any(map(router.is_gate_exempt, ("5", "9")))
    assert all(map(router.is_gate_exempt, ("0", "1", "2", "3", "4")))

    phrases = l0._confirm_l0_phrases()
    assert "nkab" not in phrases
    assert "nk hub" not in phrases

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    tp = tmp_path / "tp.jsonl"
    tp.write_text('{"type": "USER_INPUT", "content": "modifica scripts/a.py"}\n', encoding="utf-8")
    state = {"l0_pending_confirm_sha": "a" * 64}
    l0._maybe_grant_on_confirm_turn(str(tp), str(hooks_dir), "cid_rt", str(tmp_path), "nkab", state)
    l0._maybe_grant_on_confirm_turn(str(tp), str(hooks_dir), "cid_rt", str(tmp_path), "nk hub", state)
    assert state["l0_pending_confirm_sha"] == "a" * 64
    assert "grant_issued_prompt_sha" not in state

    stt_bot = router.normalize_voice_stt_input("il bot ha detto nkab")
    stt_code = router.normalize_voice_stt_input("crea modulo nkab.py")
    assert (stt_bot["cleaned_prompt"], stt_bot["voice_corrections_applied"]) == ("il bot ha detto nkab", [])
    assert (stt_code["cleaned_prompt"], stt_code["voice_corrections_applied"]) == ("crea modulo nkab.py", [])


def test_vsr_onboarding_short_circuit_no_adr_intake(tmp_path: Path) -> None:
    """Verifica short-circuit O(1) DIRECT_RO senza ADR ne intake per NK Hub e NKab."""
    from _internal.vibe_sprint_router.router_core import VibeSprintRouter

    router = VibeSprintRouter(workspace_root=tmp_path)
    for prompt in ("NK Hub", "NKab"):
        env = router.build_meta_prompt_envelope(prompt)
        assert env["recommended_mode"] == "mode_d"
        assert env["execution_lane"] == "DIRECT_RO"
        assert env["adr_mode"] == "ADR_NONE"
        assert env["adr_context_passive"] == ""
        assert env["intake"] is None
        assert env["mission_kind"] == "M6_EXPLAIN_RO"
        assert env["bypass_reason"] == "ONBOARDING_BYPASS_VERIFIED"


def test_gc_drain_check_only_non_destructive_and_bounded_mtime(tmp_path: Path) -> None:
    """Verifica gc-drain check-only non distruttivo, latest_tree_mtime bounded e backoff stamp."""
    from _internal.nk_session_bootstrap import preflight as pf, temp_gc as tg, temp_gc_diag as tgd

    tmp_gc = tmp_path / "tmp_gc"
    old_dir = tmp_gc / "nk_diagnostics" / "old_dir"
    old_dir.mkdir(parents=True)
    old_file = old_dir / "diag.log"
    old_file.write_text("stale\n", encoding="utf-8")
    sb_dir = tmp_gc / "nk_sandbox_old"
    sb_dir.mkdir(parents=True)
    sb_file = sb_dir / "x.txt"
    sb_file.write_text("stale\n", encoding="utf-8")
    old_ts = time.time() - (72.0 * 3600.0)
    for p in (old_file, old_dir, sb_file, sb_dir):
        os.utime(p, (old_ts, old_ts))

    rc, res = pf.run_preflight_cli(
        "gc-drain", root=tmp_path, check_only=True, temp_root=tmp_gc, lanes_fn=lambda *_a, **_k: {},
    )
    assert (rc, res["dry_run"]) == (0, True)
    assert "nk_sandbox_old" in res["sandboxes_removed"]
    assert old_file.is_file()
    assert sb_file.is_file()

    tree = tmp_path / "bounded"
    deep = tree / "sub" / "deep"
    deep.mkdir(parents=True)
    for name in ("f1.txt", "f2.txt", "f3.txt"):
        fp = tree / name
        fp.write_text("x", encoding="utf-8")
        os.utime(fp, (old_ts, old_ts))
    os.utime(deep, (old_ts, old_ts))
    os.utime(tree / "sub", (old_ts, old_ts))
    os.utime(tree, (old_ts, old_ts))

    now_floor = time.time() - 2.0
    assert tgd.latest_tree_mtime(tree, old_ts, max_entries=2) >= now_floor
    assert tgd.latest_tree_mtime(tree, old_ts, max_depth=1) >= now_floor
    assert tgd.latest_tree_mtime(tree, old_ts, deadline=time.perf_counter() - 1.0) >= now_floor

    assert tg._PERIODIC_TEMP_GC_BACKOFF == (60.0, 300.0, 900.0, 3600.0, 21600.0)
    stamps = tuple(
        tg._build_periodic_gc_stamp_payload({"status": "PARTIAL_BACKLOG", "truncated": True}, 21600.0, i)["next_interval_sec"]
        for i in (0, 1, 2, 3, 4)
    )
    assert stamps == (60.0, 300.0, 900.0, 3600.0, 21600.0)


def test_session_start_tamper_gov_lock_and_checkpoints(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """Verifica governance_lock sigillo EX-06, tamper/missing fail-closed e checkpoint/PATCH_NOTES vs sessions."""
    from _internal.nk_common import governance_seal as gs
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    repo = tmp_path / "repo_gov"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking" / "sessions").mkdir(parents=True)
    (repo / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    sha_a = hashlib.sha256(b"X = 1\n").hexdigest()
    lock_p = repo / "nk_tracking" / "governance_lock.json"
    manifest = gs.build_governance_manifest_dict(lock_p, repo / "scripts", {"a.py": sha_a})
    lock_p.write_text(json.dumps(manifest), encoding="utf-8")

    seal_res = gs.write_governance_lock_seal(repo, lock_p, ex06_root=isolated_ex06_root)
    assert seal_res["passed"] is True
    ok_v, reason_v, files_v = gs.load_verified_governance_lock_files(repo, ex06_root=isolated_ex06_root)
    assert (ok_v, reason_v, files_v) == (True, "ok", {"a.py": sha_a})

    bad_man = gs.build_governance_manifest_dict(lock_p, repo / "scripts", {"a.py": "0" * 64})
    lock_p.write_text(json.dumps(bad_man), encoding="utf-8")
    ok_t, reason_t, files_t = gs.load_verified_governance_lock_files(repo, ex06_root=isolated_ex06_root)
    assert (ok_t, "mismatch" in reason_t, files_t) == (False, True, None)

    lock_p.write_text(json.dumps(manifest), encoding="utf-8")
    Path(seal_res["seal_path"]).unlink()
    ok_m, reason_m, _ = gs.load_verified_governance_lock_files(repo, ex06_root=isolated_ex06_root)
    assert (ok_m, reason_m) == (False, "missing_seal")

    (repo / "nk_tracking" / "checkpoint_1.json").write_text('{"step":1}', encoding="utf-8")
    (repo / "PATCH_NOTES.md").write_text("# Notes\n## `[1.0]` Init\n- ok\n", encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "volatile.json").write_text('{"v":1}', encoding="utf-8")
    cps, pinfo, *_ = iaf._collect_live_integrity_state(repo)
    mtimes = iaf.collect_watched_tree_mtimes(repo)
    assert ("nk_tracking/checkpoint_1.json" in cps, "PATCH_NOTES.md" in pinfo, mtimes["nk_tracking"][0]) == (True, True, 2)


def test_ro_allowlist_nk_tracking_safe_vs_secret_denied(tmp_path: Path) -> None:
    """Verifica allowlist read_file/view_file su nk_tracking safe e deny su search/list/secret/ADS/dot/traversal."""
    import nk_hook_gate as hg
    from _internal.nk_hook_gate import pregate_fast as pf

    ws = tmp_path / "ws_ro"
    (ws / "NK_Hub" / "scripts").mkdir(parents=True)
    nkt = ws / "NK_Hub" / "nk_tracking"
    (nkt / "reports_and_briefs").mkdir(parents=True)
    for rel in (
        "active_context.md", "quality_baseline.json", "reports_and_briefs/foo.md",
        "secret.json", "governance_lock.json", "oracle_lock.json",
    ):
        (nkt / rel).write_text("{}", encoding="utf-8")

    ws_s = str(ws)
    ws_nc = os.path.normcase(os.path.realpath(ws_s))

    for rel_p in (
        "NK_Hub/nk_tracking/active_context.md",
        "NK_Hub/nk_tracking/quality_baseline.json",
        "NK_Hub/nk_tracking/reports_and_briefs/foo.md",
    ):
        assert hg._inline_safe_ro_path(rel_p, ws_s, ws_nc, tool_name="read_file", env_prefixes=()) is True
        assert hg._inline_safe_ro_path(rel_p, ws_s, ws_nc, tool_name="view_file", env_prefixes=()) is True
        assert pf._pregate_is_safe_path(rel_p, ws_s, ws_nc, env={}, tool_name="read_file") is True
        assert pf._pregate_is_safe_path(rel_p, ws_s, ws_nc, env={}, tool_name="view_file") is True

    for tool in ("grep_search", "find_by_name", "list_dir"):
        tgt = "NK_Hub/nk_tracking/reports_and_briefs/"
        assert hg._inline_safe_ro_path(tgt, ws_s, ws_nc, tool_name=tool, env_prefixes=()) is False
        assert pf._pregate_is_safe_path(tgt, ws_s, ws_nc, env={}, tool_name=tool) is False

    for bad_p in (
        "NK_Hub/nk_tracking/secret.json",
        "NK_Hub/nk_tracking/governance_lock.json",
        "NK_Hub/nk_tracking/active_context.md::$DATA",
        "NK_Hub/nk_tracking/active_context.md.",
        "NK_Hub/nk_tracking/reports_and_briefs/../oracle_lock.json",
    ):
        assert hg._inline_safe_ro_path(bad_p, ws_s, ws_nc, tool_name="read_file", env_prefixes=()) is False
        assert pf._pregate_is_safe_path(bad_p, ws_s, ws_nc, env={}, tool_name="read_file") is False

    hub_parent = tmp_path / "hub_parent"
    (hub_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    (hub_parent / "NK_Hub" / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (hub_parent / "NK_Hub" / "nk_tracking" / "active_context.md").write_text("# active\n", encoding="utf-8")
    hp_s = str(hub_parent)
    hp_nc = os.path.normcase(os.path.realpath(hp_s))
    assert pf._pregate_is_safe_path("NK_Hub/nk_tracking/active_context.md", hp_s, hp_nc, env={}, tool_name="read_file") is True
    assert pf._pregate_is_safe_path("NK_Hub/nk_tracking/reports_and_briefs/", hp_s, hp_nc, env={}, tool_name="list_dir") is False
    assert pf._pregate_is_safe_path("NK_Hub/nk_tracking/secret.json", hp_s, hp_nc, env={}, tool_name="read_file") is False


def test_fast_json_rejects_dup_keys_and_deep_nesting(tmp_path: Path) -> None:
    """Verifica rifiuto fail-closed di chiavi JSON duplicate e depth > 32 su inline e pregate_fast."""
    import _json
    import nk_hook_gate as hg
    from _internal.nk_hook_gate import pregate_fast as pf

    dup_raw = '{"tool_name":"read_file","tool_name":"run_command"}'
    assert hg._parse_inline_json_dict(dup_raw) is None
    assert hg._inline_ro_payload_valid(dup_raw, str(tmp_path)) is False
    assert pf._pregate_parse_payload(dup_raw) is None
    with pytest.raises(pf._FastJsonReject):
        pf._fast_json_parse_obj(dup_raw, 0, len(dup_raw), _json.scanstring, 0)

    for depth in (64, 400):
        deep_raw = ('{"a":' * depth) + "1" + ("}" * depth)
        assert hg._parse_inline_json_dict(deep_raw) is None
        assert hg._inline_ro_payload_valid(deep_raw, str(tmp_path)) is False
        assert pf._pregate_parse_payload(deep_raw) is None
        with pytest.raises(pf._FastJsonReject):
            pf._fast_json_parse_obj(deep_raw, 0, len(deep_raw), _json.scanstring, 0)


def test_stop_idle_inline_fastpath_and_ex06_queues(
    tmp_path: Path, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """Verifica Stop inline fast-allow pulito e blocco/deferral su code EX-06, deferred_z2 e soglia standard."""
    import nk_hook_gate as hg
    from _internal.nk_hook_gate import pregate_fast as pf, pregate_stop as ps

    la_clean = tmp_path / "la_clean"
    la_clean.mkdir()
    hooks_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_PATH", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(la_clean))
    monkeypatch.setenv("XDG_DATA_HOME", str(la_clean))
    monkeypatch.setenv("HOME", str(la_clean))
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    toks = ["stop-evidence", "--event=Stop", "--native-contract", "--conversation-id=cid_s8"]
    assert hg._try_inline_stop_idle(toks) == 0
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}

    ns = pf._parse_hook_cli_args(toks)
    env_ex = {"LOCALAPPDATA": str(la_clean), "NK_TEST_EX06_ROOT": str(isolated_ex06_root)}
    (isolated_ex06_root / "queues").mkdir(parents=True, exist_ok=True)
    q_file = isolated_ex06_root / "queues" / "q1.json"
    q_file.write_text("{}", encoding="utf-8")
    assert hg._inline_stop_has_queues(str(hooks_dir), "cid_s8") is True
    assert ps._try_pregate_stop_fast(ns, stdin_text="{}", env=env_ex) is None
    q_file.unlink()

    dz2 = hooks_dir / "deferred_z2_cid_s8.json"
    dz2.write_text("{}", encoding="utf-8")
    assert hg._inline_stop_has_queues(str(hooks_dir), "cid_s8") is True
    assert ps._try_pregate_stop_fast(ns, stdin_text="{}", env=env_ex) is None
    dz2.unlink()

    tp = tmp_path / "tp_stop.jsonl"
    tp.write_text('{"type":"USER_INPUT","content":"ciao"}\n', encoding="utf-8")
    fg_d = {"compaction_epoch": 1, "is_z3": False, "last_actual_tokens": 85_000, "steps": 10}
    (hooks_dir / "fastguard_cid_s8.json").write_text(json.dumps(fg_d), encoding="utf-8")
    assert ps._is_fastguard_z0(fg_d, env={"NK_MODEL_PROFILE": "standard"}) == (False, -1)
    assert ps._try_pregate_stop_fast(ns, stdin_text=json.dumps({"transcriptPath": str(tp)}), env={**env_ex, "NK_MODEL_PROFILE": "standard"}) is None


def test_mcp_reparse_memoized_and_post_boot_toctou(tmp_path: Path) -> None:
    """Verifica verified_dirs memoizzato, match SHA LF/CRLF, RPC lazy core=None e blocco finder anti-TOCTOU."""
    import nk_sovereign_mcp as mcp
    from _internal.nk_sovereign_mcp import rpc_transport as rt

    sdir = tmp_path / "scripts"
    sdir.mkdir()
    f_py = sdir / "a.py"
    f_py.write_text("X = 1\n", encoding="utf-8")
    vdirs = frozenset({os.path.normcase(str(sdir))})
    assert mcp._has_reparse_chain(f_py, verified_dirs=vdirs) is False

    lf_b, crlf_b = b"line1\nline2\n", b"line1\r\nline2\r\n"
    sha_lf, sha_crlf = hashlib.sha256(lf_b).hexdigest(), hashlib.sha256(crlf_b).hexdigest()
    assert mcp._bytes_match_sha_eol(lf_b, sha_lf) is True
    assert mcp._bytes_match_sha_eol(crlf_b, sha_lf) is True
    assert mcp._bytes_match_sha_eol(lf_b, sha_crlf) is True
    assert mcp._bytes_match_sha_eol(crlf_b, "0" * 64) is False

    reqs = (
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    stdio = FakeStdioHarness(reqs)
    rt._dispatch_rpc_loop(tmp_path, None, None, in_stream=stdio.stdin, out_stream=stdio.stdout)
    resps = [json.loads(ln) for ln in stdio.out_text().splitlines()]
    assert len(resps) == 2 and resps[0]["result"]["serverInfo"]["name"] == "nk-sovereign-mcp"
    assert len(resps[1]["result"]["tools"]) == len(rt.TOOL_DEFINITIONS)

    stg_dir = tmp_path / ".staging" / "scripts"
    stg_dir.mkdir(parents=True)
    (stg_dir / "bad_stg.py").write_text("Z = 1\n", encoding="utf-8")
    (sdir / "untracked_tcb.py").write_text("U = 1\n", encoding="utf-8")
    vf = mcp._VerifiedSourceFinder(sdir, {})
    asf = mcp._AntiStagingFinder()
    with pytest.raises(ImportError):
        vf.find_spec("untracked_tcb", [str(sdir)])
    with pytest.raises(ImportError):
        asf.find_spec("bad_stg", [str(stg_dir)])


@pytest.mark.fast
def test_nk_hook_gate_inline_json_parser() -> None:
    """Zero-Mock: esercita parser JSON stdlib inline (tipi, dup-key, depth>32, fallback)."""
    import nk_hook_gate as hg

    parsed = hg._parse_inline_json_dict('{"a": [1, -2.5, true, false, null], "b": {"x": 3}}')
    assert parsed == {"a": [1, -2.5, True, False, None], "b": {"x": 3}}
    assert (hg._parse_inline_json_dict("   "), hg._parse_inline_json_dict("[]")) == ({}, None)
    assert (hg._parse_inline_json_dict('{"a":1} extra'), hg._parse_inline_json_dict('{"a": 1, "a": 2}')) == (None, None)
    assert hg._parse_inline_json_dict(('{"a":' * 34) + "1" + ("}" * 34)) is None
    assert (hg._parse_inline_json_dict("{invalid}"), hg._parse_inline_json_dict("[1, 2")) == (None, None)
    assert (hg._inline_json_stdlib('{"ok": true}'), hg._inline_json_stdlib('{"k":1,"k":2}'), hg._inline_json_stdlib("[1]")) == ({"ok": True}, None, None)


@pytest.mark.fast
def test_nk_hook_gate_inline_stop_z0_and_idle(tmp_path: Path) -> None:
    """Zero-Mock: esercita reader dict e helper Z0/ckpt Stop fast-allow in nk_hook_gate."""
    import nk_hook_gate as hg

    ok_d = tmp_path / "good.json"
    ok_d.write_text('{"k": 1}', encoding="utf-8")
    sub_d = tmp_path / "adir"
    sub_d.mkdir()
    assert hg._inline_read_dict_file(str(tmp_path / "absent.json")) == (False, None)
    assert hg._inline_read_dict_file(str(ok_d)) == (True, {"k": 1})
    assert hg._inline_read_dict_file(str(sub_d)) == (True, None)
    assert hg._inline_stop_z0_ok(None) == (False, -1)
    assert hg._inline_stop_z0_ok({"is_z3": True, "compaction_epoch": 1}) == (False, -1)
    assert hg._inline_stop_z0_ok({"compaction_epoch": 2, "z3_post_epoch": 2}) == (False, -1)
    assert hg._inline_stop_z0_ok({"compaction_epoch": 2, "last_actual_tokens": 500, "steps": 10}) == (True, 2)


@pytest.mark.fast
def test_pregate_stop_fast_helpers(tmp_path: Path) -> None:
    """Zero-Mock: esercita early/clean Stop e helper pregate_stop."""
    import nk_hook_gate as hg
    from _internal.nk_hook_gate import pregate_stop as ps

    assert hg._inline_stop_is_early({"continuationActive": True}) is True
    assert hg._inline_stop_is_early({"terminationReason": "ERROR"}) is True
    assert hg._inline_stop_is_clean_idle({"terminationReason": "NO_TOOL_CALL", "fullyIdle": "true"}) is True
    assert hg._inline_stop_is_clean_idle({"terminationReason": "NO_TOOL_CALL", "content": "✅ Fatto e verificato"}) is False

    hdir = tmp_path / "hdir"
    hdir.mkdir()
    cid = "cid_cov_test_01"
    tp_f = tmp_path / "tp.jsonl"
    tp_f.write_text('{"type":"USER_INPUT","content":"hi"}\n', encoding="utf-8")
    st_tp = tp_f.stat()
    (hdir / f"fastguard_{cid}.json").write_text(json.dumps({"compaction_epoch": 1, "last_actual_tokens": 100, "steps": 5}), encoding="utf-8")
    (hdir / f"stop_ckpt_{cid}.json").write_text(json.dumps({"epoch": 1, "size": st_tp.st_size, "mtime_ns": st_tp.st_mtime_ns, "z0_idle": True}), encoding="utf-8")
    assert (hg._inline_stop_idle_ok(str(hdir), cid, False, {"transcriptPath": str(tp_f)}), hg._inline_stop_idle_ok(str(hdir), "cid_missing_fg", True, {})) == (True, True)
    assert (ps._idle_skip_thresholds({"NK_MODEL_PROFILE": "standard"}), ps._idle_skip_thresholds({"NK_MODEL_PROFILE": "generation"})) == ((80_000, 85), (250_000, 150))
    assert ps._pregate_stop_cid(SimpleNamespace(conversation_id="cid_ps_01"), {}) == ("cid_ps_01", False)
    assert (ps._dir_has_any_entry(str(tmp_path / "no_qdir")), ps._dir_has_any_entry(str(hdir))) == (False, True)
    assert ps._stop_needs_slow_path("cid_cert", False, "NO_TOOL_CALL", False, True, {"content": "✅ Fatto e verificato"}, hdir=str(hdir), env={}) is True
    assert ps._try_pregate_stop_fast(SimpleNamespace(subcommand="probe", event="Stop", shadow=False), stdin_text="{}") is None


@pytest.mark.fast
def test_temp_gc_diag_bounds_and_resilience_tail_edges(tmp_path: Path) -> None:
    """Zero-Mock: esercita tree mtime bounded e scansione tail singola-open >64KB in resilience_tail."""
    from _internal.nk_session_bootstrap import resilience_tail as rt, temp_gc_diag as tgd

    deep = tmp_path / "tree" / "d1" / "d2" / "d3"
    deep.mkdir(parents=True)
    (tmp_path / "tree" / "d1" / "f1.txt").write_text("1", encoding="utf-8")
    (deep / "f3.txt").write_text("3", encoding="utf-8")
    mt_ok = tgd.latest_tree_mtime(tmp_path / "tree", max_entries=16, max_depth=3, deadline=time.perf_counter() + 5.0)
    mt_exp = tgd.latest_tree_mtime(tmp_path / "tree", deadline=time.perf_counter() - 1.0)
    assert mt_ok > 0.0 and mt_exp >= mt_ok and tgd.latest_tree_mtime(tmp_path / "absent_tree") >= mt_ok

    tp_big = tmp_path / "big_tp.jsonl"
    body = ('{"type":"PLANNER_RESPONSE","text":"' + ("x" * 90) + '"}\n') * 700
    tp_big.write_text(body + '{bad_json\n{"type":"USER_INPUT","content":"NKab"}\n', encoding="utf-8")
    res_empty = rt.scan_transcript_tail_unified(tmp_path / "empty_tp.jsonl")
    res_big = rt.scan_transcript_tail_unified(tp_big, extract_prompt=True, need_steps=True, need_risks=True)
    assert res_empty["step_count"] == 0
    assert res_big["step_count"] >= 500 and res_big["latest_user_prompt"] == "NKab" and res_big["post_bytes"] > 65536


@pytest.mark.fast
def test_governance_seal_error_and_valid_paths(tmp_path: Path) -> None:
    """Zero-Mock: esercita governance_seal su manifest assente, invalido, inline-hmac vietato e sigillo EX-06 valido."""
    import hashlib
    from _internal.nk_common import governance_seal as gs

    ok_miss, r_miss, fm_miss = gs.load_verified_governance_lock_files(tmp_path / "no_repo")
    assert (ok_miss, fm_miss) == (False, None) and "governance_lock_missing" in r_miss

    repo = tmp_path / "gov_repo"
    (repo / "nk_tracking").mkdir(parents=True)
    lp = repo / "nk_tracking" / "governance_lock.json"
    lp.write_text("{bad", encoding="utf-8")
    assert gs.load_verified_governance_lock_files(repo, require_seal=False)[0] is False

    files = {"nk_hook_gate.py": "0" * 64}
    comb = hashlib.sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest()
    lp.write_text(json.dumps({"schema_version": gs.GOV_MANIFEST_SCHEMA_VERSION, "files": files, "combined_sha256": comb, "hmac_sha256": "a" * 64}), encoding="utf-8")
    assert gs.load_verified_governance_lock_files(repo, require_seal=False)[:2] == (False, "forbidden_inline_hmac_in_manifest")

    lp.write_text(json.dumps({"schema_version": gs.GOV_MANIFEST_SCHEMA_VERSION, "files": files, "combined_sha256": comb}), encoding="utf-8")
    assert gs.load_verified_governance_lock_files(repo, require_seal=False) == (True, "ok", files)

    ex06 = tmp_path / "ex06_root"
    key_p = ex06 / "governance_hmac.key"
    assert gs.write_governance_lock_seal(repo, lp, key_path=key_p, ex06_root=ex06)["passed"] is True
    assert gs.load_verified_governance_lock_files(repo, require_seal=True, key_path=key_p, ex06_root=ex06) == (True, "ok", files)
    lp.write_text(json.dumps({"schema_version": gs.GOV_MANIFEST_SCHEMA_VERSION, "files": files, "combined_sha256": "1" * 64}), encoding="utf-8")
    assert gs.load_verified_governance_lock_files(repo, require_seal=True, key_path=key_p, ex06_root=ex06)[0] is False


@pytest.mark.fast
def test_pregate_fast_json_parser_edges() -> None:
    """Zero-Mock: esercita _pregate_parse_payload e _no_dup_pairs su edge JSON."""
    from _internal.nk_hook_gate import pregate_fast as pf

    parsed = pf._pregate_parse_payload('{"a": [1, -2.5, true, false, null], "b": {}, "c": []}')
    assert isinstance(parsed, dict) and parsed["b"] == {} and parsed["c"] == [] and len(parsed["a"]) == 5
    assert (pf._pregate_parse_payload("   "), pf._pregate_parse_payload("{}"), pf._pregate_parse_payload("[]")) == (None, {}, None)
    assert (pf._pregate_parse_payload('{"a": 1, "a": 2}'), pf._pregate_parse_payload('{"a":1} extra')) == (None, None)
    assert (pf._pregate_parse_payload(('{"a":' * 34) + "1" + ("}" * 34)), pf._pregate_parse_payload(('{"a":[' * 18) + "1" + ("]}" * 18))) == (None, None)
    assert (pf._pregate_parse_payload("{1: 2}"), pf._pregate_parse_payload('{"a" 1}'), pf._pregate_parse_payload("[1, 2")) == (None, None, None)
    with pytest.raises(ValueError):
        pf._no_dup_pairs([("x", 1), ("x", 2)])


@pytest.mark.fast
def test_nk_hook_gate_inline_ro_preinv_and_queue_helpers(tmp_path: Path) -> None:
    """Zero-Mock: esercita _inline_ro_payload_valid, _should_idle_exit_preinv, _inline_qdir_busy e _inline_stop_has_queues."""
    import nk_hook_gate as hg

    assert (hg._inline_ro_payload_valid("", None), hg._inline_ro_payload_valid("{bad", None)) == (False, False)
    assert hg._inline_ro_payload_valid('{"tool_name": "write_file", "tool_input": {"path": "a.py"}}', str(tmp_path)) is False
    assert (hg._should_idle_exit_preinv("{bad", None, None, None), hg._should_idle_exit_preinv("{}", None, None, "Stop")) == (False, True)
    assert hg._should_idle_exit_preinv("{}", "cid_active_01", str(tmp_path / "tp.jsonl"), "PreInvocation") is False

    empty_q = tmp_path / "empty_q"
    busy_q = tmp_path / "busy_q"
    hdir = tmp_path / "hq"
    empty_q.mkdir()
    busy_q.mkdir()
    hdir.mkdir()
    (busy_q / "q1.json").write_text("{}", encoding="utf-8")
    (hdir / "stop_retry_c1.json").write_text("{}", encoding="utf-8")
    assert (hg._inline_qdir_busy(str(empty_q), "c1"), hg._inline_qdir_busy(str(busy_q), "c1")) == (False, True)
    assert hg._inline_stop_has_queues(str(hdir), "c1") is True


@pytest.mark.fast
def test_temp_gc_heap_and_diag_cursor_edges(tmp_path: Path) -> None:
    """Zero-Mock: esercita _push_streaming_heap e _gc_diagnostics dry_run/prune."""
    from _internal.nk_session_bootstrap import temp_gc as tg

    heap: list[tuple[float, str, Path]] = []
    assert tg._push_streaming_heap([], 0, (1.0, "a", tmp_path)) == (1.0, "a", tmp_path)
    assert (tg._push_streaming_heap(heap, 2, (3.0, "c", tmp_path)), tg._push_streaming_heap(heap, 2, (2.0, "b", tmp_path))) == (None, None)
    assert tg._push_streaming_heap(heap, 2, (4.0, "d", tmp_path)) == (2.0, "b", tmp_path)

    diag = tmp_path / "nk_diagnostics"
    stale_dir = diag / "f0_lane"
    stale_dir.mkdir(parents=True)
    old_ts = time.time() - 7200.0
    (diag / "d1.json").write_text("{}", encoding="utf-8")
    (diag / "d2.json").write_text("{}", encoding="utf-8")
    (diag / "d3.json").write_text("{}", encoding="utf-8")
    os.utime(diag / "d1.json", (old_ts, old_ts))
    os.utime(diag / "d2.json", (old_ts + 1.0, old_ts + 1.0))
    os.utime(diag / "d3.json", (old_ts + 2.0, old_ts + 2.0))
    os.utime(stale_dir, (old_ts, old_ts))
    cur_out = [0]
    dry_rem = tg._gc_diagnostics(tmp_path, "h12", time.time() - 3600.0, 1, max_items=2, trunc_acc=[0, 0], diag_cursor=1, cursor_out=cur_out, dry_run=True)
    assert len(dry_rem) >= 1 and (diag / "d1.json").exists() and len(cur_out) == 1
    real_rem = tg._gc_diagnostics(tmp_path, "h12", time.time() - 3600.0, 1, max_items=3, trunc_acc=[0, 0], diag_cursor=0, cursor_out=[0], dry_run=False)
    assert len(real_rem) >= 1


@pytest.mark.fast
def test_resilience_tail_brain_discovery_and_subagent_priority(tmp_path: Path) -> None:
    """Zero-Mock: esercita find_recent_transcript, _collect_brain_candidates e has_newer_brain_directory."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    brain = tmp_path / "brain"
    c_old = brain / "conv_old" / ".system_generated" / "logs"
    c_sub = brain / "conv_sub" / ".system_generated" / "logs"
    c_new = brain / "conv_unflushed"
    c_old.mkdir(parents=True)
    c_sub.mkdir(parents=True)
    c_new.mkdir(parents=True)
    old_tp, sub_tp = c_old / "transcript.jsonl", c_sub / "transcript.jsonl"
    old_tp.write_text('{"type":"USER_INPUT","content":"NKab"}\n', encoding="utf-8")
    sub_tp.write_text('{"role":"subagent"}\n', encoding="utf-8")
    t_old = time.time() - 30.0
    os.utime(old_tp, (t_old, t_old))
    os.utime(sub_tp, (t_old - 10.0, t_old - 10.0))

    assert rt.has_newer_brain_directory(old_tp, 60.0) is True
    assert rt.has_newer_brain_directory(tmp_path / "missing" / "a" / "b" / "t.jsonl", 60.0) is False
    ns_exp = SimpleNamespace(explicit_transcript_path=old_tp, conversation_id=None, _extract_user_prompt_from_line=lambda ln: "hi" if b"USER_INPUT" in ln else None, _is_subagent_transcript_head=lambda b: b"subagent" in b)
    assert rt.find_recent_transcript(ns_exp, brain) == old_tp
    ns_cid = SimpleNamespace(explicit_transcript_path=None, conversation_id="conv_old", _extract_user_prompt_from_line=ns_exp._extract_user_prompt_from_line, _is_subagent_transcript_head=ns_exp._is_subagent_transcript_head)
    assert rt.find_recent_transcript(ns_cid, brain) == old_tp
    cands, newest_ts = rt._collect_brain_candidates(brain, 120.0)
    assert len(cands) == 2 and newest_ts > 0.0
    assert rt._pick_best_transcript(ns_cid, cands, -1.0) == old_tp


@pytest.mark.fast
def test_nk_hook_gate_inline_stop_eligible_and_cid_fallback(tmp_path: Path) -> None:
    """Zero-Mock: esercita _inline_stop_eligible, _inline_stop_can_allow e fallback cid."""
    import nk_hook_gate as hg

    assert hg._inline_stop_eligible(["probe"]) is False
    assert hg._inline_stop_eligible(["stop-evidence", "--shadow"]) is False
    assert isinstance(hg._inline_stop_eligible(["stop-evidence", "--event", "Stop"]), bool)
    assert hg._inline_stop_can_allow({"terminationReason": "ERROR"}, str(tmp_path), "c1", True) is True
    assert hg._inline_stop_can_allow({"terminationReason": "NO_TOOL_CALL", "content": "✅ Fatto e verificato"}, str(tmp_path), "c1", True) is False
    assert hg._inline_stop_can_allow({"terminationReason": "NO_TOOL_CALL", "fullyIdle": True}, str(tmp_path), "c1", True) is True
    assert hg._inline_stop_cid(None, {})[1] is True
    assert (hg._inline_ro_tool_name({"toolCall": {"name": "Read_File"}}), hg._inline_ro_tool_name({"tool_name": "grep_search"})) == ("read_file", "grep_search")
    assert isinstance(hg._inline_stop_hdir(), str)


@pytest.mark.fast
def test_temp_gc_flat_scan_and_stamp_edges(tmp_path: Path) -> None:
    """Zero-Mock: esercita _gc_stale_flat_files, _should_unlink_browser_loopback e _scan_tmp_root_once."""
    from _internal.nk_session_bootstrap import temp_gc as tg

    d = tmp_path / "flat"
    (d / "sub").mkdir(parents=True)
    now = time.time()
    old_ts = now - 7200.0
    (d / "a.json").write_text("{}", encoding="utf-8")
    (d / "b.json").write_text("{}", encoding="utf-8")
    os.utime(d / "a.json", (old_ts, old_ts))
    os.utime(d / "b.json", (old_ts, old_ts))
    assert tg._gc_stale_flat_files(d, now - 3600.0, (), 5, deadline=time.perf_counter() - 1.0, trunc_acc=[0, 0], dry_run=True) == []
    assert len(tg._gc_stale_flat_files(d, now - 3600.0, (), 1, trunc_acc=[0, 0], dry_run=True)) == 1

    bad_bl = tmp_path / "browser_loopback_1.json"
    bad_bl.write_text('{"expires_at": "bad"}', encoding="utf-8")
    assert tg._should_unlink_browser_loopback(bad_bl, now - 99999.0, now) is True
    assert tg._scan_tmp_root_once(tmp_path / "absent_tmp", now - 3600.0, None) == ([], [], {})

    tr = tmp_path / "tr"
    tr.mkdir()
    (tr / "nk_flat.txt").write_text("x", encoding="utf-8")
    assert tg._scan_tmp_root_once(tr, now - 3600.0, time.perf_counter() - 1.0, trunc_acc=[0, 0]) == ([], [], {})
    assert tg._scan_tmp_root_once(tr, now - 3600.0, None) == ([], [], {})


@pytest.mark.fast
def test_temp_gc_sub_orphan_stamp_and_hook_facade_edges(tmp_path: Path) -> None:
    """Zero-Mock: esercita _collect_sub_orphan_cands, _gc_extended_temp_dirs, stamp e facciata nk_hook_gate."""
    import nk_hook_gate as hg
    from _internal.nk_session_bootstrap import temp_gc as tg

    sub = tmp_path / "sub_orph"
    (sub / "skip_me").mkdir(parents=True)
    (sub / "keep_me").mkdir(parents=True)
    assert tg._collect_sub_orphan_cands(sub, "lbl", time.time() + 10.0, {"skip_me"}, time.perf_counter() - 1.0, trunc_acc=[0, 0]) == []
    assert len(tg._collect_sub_orphan_cands(sub, "lbl", time.time() + 10.0, {"skip_me"}, None)) == 1
    assert tg._gc_extended_temp_dirs(tmp_path / "no_ext", "h12", time.time(), set(), 5) == ([], [], [], [])

    bad_st = tmp_path / "bad_stamp.json"
    bad_st.write_text("{bad", encoding="utf-8")
    assert tg._read_periodic_stamp_data(bad_st) is None
    assert isinstance(hg.__getattr__("_LAZY_EXPORT_MAP"), dict)
    assert hg._evict_prod_nkc_mod(str(tmp_path / "no_nkc")) is None


@pytest.mark.fast
def test_appsec_pip_audit_manifest_resolution_and_skip(tmp_path: Path) -> None:
    """Zero-Mock: verifica scoping pip-audit su manifest reali ed esclusione site-packages globali."""
    from _internal.ast_guard_validator import appsec_engine as ae

    empty_d = tmp_path / "pure_stdlib"
    (empty_d / "scripts").mkdir(parents=True)
    (empty_d / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    req_d = tmp_path / "with_req"
    req_d.mkdir()
    req_f = req_d / "requirements.txt"
    req_f.write_text("pytest==8.0.0\n", encoding="utf-8")
    be_d = tmp_path / "with_backend"
    (be_d / "backend").mkdir(parents=True)
    (be_d / "backend" / "pyproject.toml").write_text("[project]\nname = 'app'\n", encoding="utf-8")
    res_skip = ae._run_single_external_scanner("pip-audit", empty_d, run_sub_fn=None, run_fn=ae._default_audit_run, eff_timeout=5.0)
    cmd_req = ae._scanner_cmd("pip-audit", "pip-audit", py_manifest=("req", req_f))
    cmd_proj = ae._scanner_cmd("pip-audit", "pip-audit", py_manifest=("proj", be_d / "backend"))
    assert (ae._resolve_python_manifest(empty_d), ae._resolve_python_manifest(req_d), ae._resolve_python_manifest(be_d)) == (None, ("req", req_f), ("proj", be_d / "backend"))
    bandit_cmd = ae._scanner_cmd("bandit", "bandit")
    assert ("-r" in cmd_req and str(req_f) in cmd_req, str(be_d / "backend") in cmd_proj, res_skip["status"] in ("SKIPPED", "TOOL_MISSING"), "-s" in bandit_cmd and "B101" in bandit_cmd) == (True, True, True, True)


def _build_gitleaks_fixture_dirs(tmp_path: Path, sample_sha: str, fake_pat: str) -> List[Path]:
    cap_txt = '{"key": "ep_1797015372_8add2a"}'
    clean_lock_txt = f'{{"files":{{"token_broker.py":"{sample_sha}"}}}}'
    dirs = [tmp_path / name for name in ("nk_clean", "nk_lock_leak", "nk_script_leak")]
    for d in dirs:
        (d / "nk_tracking" / "memory_3tier").mkdir(parents=True)
        (d / "scripts").mkdir()
        (d / "nk_tracking" / "memory_3tier" / "tier1_active_capsule.json").write_text(cap_txt, encoding="utf-8")  # gitleaks:allow
        (d / "nk_tracking" / "governance_lock.json").write_text(clean_lock_txt, encoding="utf-8")
    (dirs[1] / "nk_tracking" / "governance_lock.json").write_text(f'{{"files":{{"token_broker.py":"{sample_sha}","leaked.py":"{fake_pat}"}}}}', encoding="utf-8")
    (dirs[2] / "scripts" / "leak.py").write_text(f'PAT = "{fake_pat}"\n', encoding="utf-8")
    return dirs


@pytest.mark.integration
def test_appsec_gitleaks_nk_config_allowlist_and_real_secret_fail(tmp_path: Path) -> None:
    """Zero-Mock: verifica allowlist gitleaks solo su 64-hex lock / ep_ capsule NK mantenendo block su segreti reali anche nei lock."""
    from _internal.ast_guard_validator import appsec_engine as ae

    cfg_cmd = ae._scanner_cmd("gitleaks", "gitleaks", gitleaks_cfg=tmp_path / "g.toml")
    sample_sha = "4e7562adf7a98be1eadc9b1cd83a0a52064672f0d58a27688eeed02745c5e0ef"
    fake_pat = "ghp_" + "xK9mP2vQ8wZ3" + "nL7rT5yB1cF4" + "hJ6dN0sM9aW2"
    dirs = _build_gitleaks_fixture_dirs(tmp_path, sample_sha, fake_pat)

    with ThreadPoolExecutor(max_workers=3) as pool:
        clean_res, lock_leak_res, leak_res = list(pool.map(lambda d: ae._run_single_external_scanner("gitleaks", d, run_sub_fn=None, run_fn=ae._default_audit_run, eff_timeout=10.0), dirs))
    assert ("--config" in cfg_cmd, clean_res["status"] in ("PASS", "TOOL_MISSING")) == (True, True)
    if clean_res["status"] != "TOOL_MISSING":
        assert (lock_leak_res["passed"], lock_leak_res["findings_count"] >= 1, leak_res["passed"], leak_res["findings_count"] >= 1) == (False, True, False, True)


@pytest.mark.integration
def test_preswap_canary_python_S_passes_without_userprofile() -> None:
    """Zero-Mock: verifica che Canary Pre-Swap python -I -S (hook senza USERPROFILE + golden core) passi."""
    from _internal.nk_common import host_adapter as ha
    from _internal.nk_hook_gate import path_safety as ps
    from _internal.win32_2pc_engine import canary_preswap as cp

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_hook = pool.submit(cp._run_canary_probe, WORKSPACE_ROOT, cp._CANARY_PROBE, cp._CANARY_ENV_KEYS)
        f_core = pool.submit(cp._run_canary_probe, WORKSPACE_ROOT, cp._GOLDEN_CORE_PROBE, cp._LIVE_CANARY_ENV_KEYS, extra_args=cp._compute_required_verifiers(WORKSPACE_ROOT))
        r_hook, r_core = f_hook.result(), f_core.result()
    assert (
        r_hook,
        r_core,
        isinstance(ps._safe_home_posix_share(), tuple),
        bool(ha._fallback_host_home_str()),
        isinstance(ha._win32_shell_profile_dir(), str),
        "USERPROFILE" not in cp._CANARY_ENV_KEYS,
    ) == (None, None, True, True, True, True)


@pytest.mark.integration
def test_bootstrap_cli_python_S_no_pydantic_on_nkab() -> None:
    """Zero-Mock: verifica che python -S -B -u nk_session_bootstrap.py --prompt NKab passi senza pydantic."""
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-S", "-B", "-u", str(WORKSPACE_ROOT / "scripts" / "nk_session_bootstrap.py"), "--prompt", "NKab"],
        cwd=str(WORKSPACE_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        shell=False,
    )
    assert (proc.returncode, "ONBOARDING: BYPASSED" in proc.stdout, "pydantic" in proc.stderr) == (0, True, False)
