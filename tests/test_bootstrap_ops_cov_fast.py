# -*- coding: utf-8 -*-
"""Fast branch coverage tests for nk_session_bootstrap verify, discovery, resilience & temp_gc."""

from __future__ import annotations

import json
import os
import time
import types
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_session_bootstrap import handoff_verify_io as hvi
from _internal.nk_session_bootstrap import resilience_tail as rt
from _internal.nk_session_bootstrap import temp_gc_ops as tgo
from _internal.nk_session_bootstrap import transcript_discovery as td

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_jsonl(path: Path, records: List[Dict[str, Any]]) -> Path:
    return _write_text(path, "\n".join(json.dumps(r) for r in records) + "\n")


def test_handoff_verify_io_cid_scope_and_meta_scan(tmp_path: Path) -> None:
    assert hvi._sanitize_cid("auto") == ""
    assert hvi._sanitize_cid("default_1") == ""
    assert hvi._sanitize_cid("../evil") == ""
    assert hvi._sanitize_cid("cid_valid-1.0") == "cid_valid-1.0"

    ws = tmp_path / "hv_ws"
    _write_text(ws / "scripts" / "a.py", "X = 1\n")
    _write_text(ws / "nk_tracking" / "active_context.md", "skip\n")
    meta: Dict[str, List[int]] = {}
    stack: List[Tuple[str, str]] = []
    excl = (
        {"__pycache__"},
        {"ignore.txt"},
        set(hvi._DEFAULT_SKIP_DIRS),
        ("nk_tracking/sessions/",),
        hvi._DEFAULT_SKIP_FILES,
    )
    with os.scandir(ws) as it:
        for e in it:
            hvi._process_meta_entry(e, "", excl, meta, stack)
    assert any(rel == "scripts" for _, rel in stack)

    assert hvi._resolve_scope_candidate(Path("C:/NK Proget/Online/app")) is None
    allowed = hvi._build_allowed_repo_roots(ws, ws)
    ext_child = (ws.parent / "NK_External_Projects" / "Demo").resolve()
    assert hvi._is_repo_root_in_scope(ws, allowed) is True
    assert hvi._is_repo_root_in_scope(ext_child, allowed) is True
    assert hvi._is_repo_root_in_scope(tmp_path / "elsewhere", allowed) is False


def test_handoff_verify_io_anchor_staging_and_patch_notes(tmp_path: Path) -> None:
    ws = tmp_path / "drift_ws"
    anc = _write_text(ws / "nk_tracking" / "anchor" / "session_anchor.jsonl", "")
    assert hvi._read_anchor_tail_cid(anc) is None
    anc.write_text("[1, 2]\n", encoding="utf-8")
    assert hvi._read_anchor_tail_cid(anc) == (None, True)
    anc.write_text("{bad\n", encoding="utf-8")
    assert hvi._read_anchor_tail_cid(anc) == (None, True)

    sess_anc = _write_jsonl(
        ws / "nk_tracking" / "sessions" / "cid_a" / "session_anchor.jsonl",
        [{"conversation_id": "cid_other"}],
    )
    assert hvi._inspect_anchor_tail(ws, "cid_a") == ("cid_other", False)
    drifts: List[str] = []
    hvi._check_anchor_cid_drift(
        ws, {"tracking_last_conversation_id": "cid_exp"}, "cid_a", (), drifts
    )
    assert "CONCURRENT_SESSION_WRITE" in drifts
    assert sess_anc.is_file()

    assert (
        hvi._has_staging_drift([{"rel_path": "a.py", "sha256": "1"}], {"staging_dirty": False})
        is True
    )
    assert hvi._has_staging_drift([], {"staging_dirty": False, "staging_entries": []}) is False
    assert (
        hvi._has_staging_drift(
            [{"rel_path": "a.py", "sha256": "2"}],
            {"staging_dirty": True, "staging_entries": [{"rel_path": "a.py", "sha256": "1"}]},
        )
        is True
    )
    assert (
        hvi._has_staging_drift(["a.py"], {"staging_dirty": True, "staging_entries": ["a.py"]})
        is False
    )

    pn_drifts: List[str] = []
    live_sha = hvi._check_patch_notes_drift(
        ws,
        {"patch_notes_head": {"patch_notes_sha256": "aaa"}},
        lambda _r: {"patch_notes_head": {"patch_notes_sha256": "bbb"}},
        pn_drifts,
    )
    assert (live_sha, pn_drifts) == ("bbb", ["SHA256_MISMATCH"])


def test_handoff_verify_io_inputs_specs_and_summary(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    hub = tmp_path / "hub"
    fb = _write_text(
        hub / "nk_tracking" / "handoff" / "next_session_prompt.md", "# [NK-HANDOFF-V2]\n"
    )
    assert hvi._find_fallback_prompt_file(proj, hub) == fb

    assert hvi._read_handoff_input(proj, None, proj / "nope.md", None, hub) == (
        None,
        "HANDOFF_FILE_NOT_FOUND",
    )
    assert hvi._read_handoff_input(proj, "   ", None, None, hub) == (None, "EMPTY_PROMPT_TEXT")
    assert hvi._read_handoff_input(proj, "valid prompt", None, None, hub) == (
        "valid prompt",
        "prompt_text",
    )
    assert hvi._read_handoff_input(proj, None, fb, None, hub)[1] == "handoff_file"
    assert hvi._read_handoff_input(proj, None, None, None, hub)[1] == "next_session_prompt"

    tr = _write_jsonl(
        proj / "tr.jsonl", [{"type": "USER_INPUT", "content": "# [NK-HANDOFF-V2]\nbody"}]
    )
    assert hvi._read_handoff_input(proj, None, None, tr, hub)[1] == "transcript"

    spoof = hvi._spoof_res(
        time.perf_counter(), "UNVERIFIED", "bad", source="cli", violations=[{"id": "V1"}]
    )
    assert (spoof["passed"], spoof["source"], len(spoof["violations"])) == (False, "cli", 1)

    specs = hvi._build_v2_repo_specs(proj, {"state_sha256": "s1"}, {}, {})
    assert specs[0][0] == proj.name
    exempt, cur, recv, snd = hvi._extract_v2_ids({"conversation_id": "c1"}, {}, "c2")
    assert (exempt, cur, recv, snd) == (("c1", "c2"), "c2", "c2", "c1")

    summ = hvi._summarize_v2_res(
        time.perf_counter(),
        "PASSIVE_STANDBY",
        {"r1": {"cache_mode": "FAST_STAT_HIT", "drifts": []}},
        "prompt_text",
    )
    assert (summ["status"], summ["cache_mode"]) == ("HANDOFF_VERIFY_OK", "FAST_STAT_HIT")


def test_transcript_discovery_warnings_and_brain_scan(tmp_path: Path) -> None:
    assert "Context warning:" in (td._build_context_warning("YELLOW", 10, 5000, {}) or "")
    assert "WARN" in (
        td._build_context_warning("WARN", 20, 10000, {"effective_context_tokens": 12000}) or ""
    )
    assert "CRITICAL" in (td._build_context_warning("RED", 30, 20000, {}) or "")
    assert "KV-Cache" in (
        td._build_context_warning("GREEN", 5, 1000, {"kv_cache_cold_risk": True}) or ""
    )
    assert td._build_context_warning("GREEN", 5, 1000, {}) is None

    brain = tmp_path / "brain"
    main_tp = _write_jsonl(
        brain / "conv_main" / ".system_generated" / "logs" / "transcript.jsonl",
        [{"type": "USER_INPUT", "content": "Hello user task"}],
    )
    sub_tp = _write_jsonl(
        brain / "conv_sub" / ".system_generated" / "logs" / "transcript.jsonl",
        [{"type": "SYSTEM_MESSAGE", "content": "<subagent_reminder>sub</subagent_reminder>"}],
    )
    stub = types.SimpleNamespace(
        conversation_id="",
        model_profile="generation",
        explicit_transcript_path=None,
        _extract_user_prompt_from_line=lambda ln: "Hello" if b"USER_INPUT" in ln else None,
        _is_subagent_transcript_head=lambda b: b"subagent_reminder" in b,
    )
    assert td.find_recent_transcript(stub, brain) == main_tp
    assert sub_tp.is_file()


def test_transcript_discovery_cache_hit_and_newer_brain_dir(tmp_path: Path) -> None:
    brain = tmp_path / "brain_c"
    main_tp = _write_jsonl(
        brain / "conv_main" / ".system_generated" / "logs" / "transcript.jsonl",
        [{"type": "USER_INPUT", "content": "Hello user task"}],
    )
    stub_cid = types.SimpleNamespace(
        conversation_id="conv_main",
        model_profile="generation",
        explicit_transcript_path=None,
    )
    assert td.find_recent_transcript(stub_cid, brain) == main_tp
    st = main_tp.stat()
    cached = {
        "conversation_id": "conv_main",
        "last_transcript_path": str(main_tp),
        "active_profile": "generation",
        "transcript_mtime": st.st_mtime,
        "transcript_size": st.st_size,
        "checks": {"context_sentry": {"passed": True, "status": "GREEN"}},
    }
    hit = td._cached_sentry_hit(stub_cid, cached, main_tp, st.st_mtime, st.st_size)
    assert hit is not None
    assert hit["status"] == "GREEN"
    assert td._cached_sentry_hit(stub_cid, cached, main_tp, st.st_mtime, st.st_size + 1) is None

    (brain / "conv_newer").mkdir()
    old_ts = time.time() - 30.0
    os.utime(main_tp, (old_ts, old_ts))
    assert td.has_newer_brain_directory(main_tp, recent_window_sec=60.0) is True


def test_resilience_tail_unified_scan_and_context_sentry(tmp_path: Path) -> None:
    rec = {
        "type": "PLANNER_RESPONSE",
        "usageMetadata": {"promptTokenCount": 60000, "cachedContentTokenCount": 0},
        "tool_calls": [{"name": "write_file"}, {"name": "write_file"}, {"name": "write_file"}],
    }
    info = rt._analyze_step_record_resilience(rec)
    assert (info["cold_miss"], info["burst"], info["has_usage"]) == (True, True, True)

    tr = _write_jsonl(
        tmp_path / "resil.jsonl",
        [
            {"type": "USER_INPUT", "content": "old prompt"},
            {"type": "CONTEXT_COMPACTION", "summary": "compacted"},
            {"type": "USER_INPUT", "content": "fresh prompt", "timestamp": "2026-04-01T00:00:00Z"},
            rec,
        ],
    )
    scan = rt.scan_transcript_tail_unified(tr, extract_prompt=True)
    assert scan["latest_user_prompt"] == "fresh prompt"
    assert scan["tail_risks"]["rpc_stream_burst_risk"] is True
    assert scan["tail_risks"]["kv_cache_cold_risk"] is True
    assert rt.scan_transcript_tail_unified(tmp_path / "absent.jsonl")["step_count"] == 0

    standalone = types.SimpleNamespace(
        explicit_transcript_path=None, conversation_id="", model_profile="generation"
    )
    cs_sa = rt.verify_context_sentry(standalone)
    assert (cs_sa["mode"], cs_sa["status"]) == ("CLI_STANDALONE", "GREEN")

    active_stub = types.SimpleNamespace(
        explicit_transcript_path=tr,
        conversation_id="cid_act",
        model_profile="generation",
        workspace_root=tmp_path,
        _fast_tail_estimate=lambda tp, sz, c, sentry=None: rt.fast_tail_estimate(
            active_stub, tp, sz, c, sentry=sentry
        ),
        _count_post_compaction_binary=lambda tp, sz: (2, sz),
        _has_compaction_candidate_bytes=lambda b: b"COMPACTION" in b,
        _find_recent_transcript=lambda _b: tr,
    )
    cs_act = rt.verify_context_sentry(active_stub, use_fast_cache=False)
    assert cs_act["mode"] == "ACTIVE_SESSION"
    assert cs_act["rpc_stream_burst_risk"] is True


def test_temp_gc_ops_predicates_scanners_and_adaptive_stamp(tmp_path: Path) -> None:
    now_ts = time.time()
    old_ts = now_ts - 7200.0
    assert tgo._compute_deadline(None) is None
    assert tgo._slice_cat_deadline(None, 2) is None
    assert tgo._budget_exhausted(5, 5, None) is True

    trunc = [0, 0]
    tgo._mark_trunc(trunc, 3)
    assert trunc == [1, 3]

    diag_f = _write_text(tmp_path / "old_diag.log", "log")
    assert tgo._unlink_stale_diags([(old_ts, "old_diag.log", diag_f)], now_ts - 60.0, None) == [
        "old_diag.log"
    ]

    wal_ok = _write_text(tmp_path / "w1.json", json.dumps({"state": "COMMITTED"}))
    os.utime(wal_ok, (old_ts, old_ts))
    assert tgo._is_orphan_wal_file_safe_to_gc(wal_ok, now_ts - 60.0) is True
    wal_miss = _write_text(
        tmp_path / "w2.json",
        json.dumps({"state": "PENDING", "target_path": str(tmp_path / "gone")}),
    )
    os.utime(wal_miss, (old_ts, old_ts))
    assert tgo._is_orphan_wal_file_safe_to_gc(wal_miss, now_ts - 60.0) is True

    br_exp = _write_text(tmp_path / "b1.json", json.dumps({"expires_at": now_ts - 10.0}))
    assert tgo._should_unlink_browser_loopback(br_exp, now_ts, now_ts) is True
    br_bad = _write_text(tmp_path / "b2.json", "{corrupt")
    assert tgo._should_unlink_browser_loopback(br_bad, old_ts, now_ts) is True

    scan_root = tmp_path / "tmp_scan"
    for name in ("nk_hooks", "nk_2pc_journal_1", "nk_sandbox_1", "nk_sbfl_1"):
        d = scan_root / name
        d.mkdir(parents=True)
        os.utime(d, (old_ts, old_ts))
    jrn, sb, orph = tgo._scan_tmp_root_once(scan_root, now_ts - 60.0, None)
    assert (len(jrn), len(sb), len(orph)) == (1, 1, 1)


def test_temp_gc_ops_adaptive_stamp_and_queues(tmp_path: Path) -> None:
    stamp_dir = tmp_path / "stamps"
    stamp_dir.mkdir()
    assert tgo.is_periodic_temp_gc_due(stamp_dir) is True
    pl_trunc = tgo._build_periodic_gc_stamp_payload(
        {"status": "PARTIAL", "truncated": True}, 21600.0, 1
    )
    assert (pl_trunc["next_interval_sec"], pl_trunc["consecutive_partial"]) == (300.0, 2)
    pl_ok = tgo._build_periodic_gc_stamp_payload({"status": "OK", "truncated": False}, 21600.0, 2)
    assert (pl_ok["next_interval_sec"], pl_ok["consecutive_partial"]) == (21600.0, 0)
    _write_text(stamp_dir / tgo._PERIODIC_TEMP_GC_STAMP, json.dumps(pl_ok))
    assert tgo.is_periodic_temp_gc_due(stamp_dir) is False
    assert tgo._extract_nonneg_int({"k": 4}, "k") == 4
    assert "session_bootstrap_state_a" in tgo._build_bootstrap_keep("a", {"b"})
    assert tgo._filter_remaining_top_queues(
        [[(tmp_path, "rm", 1.0), (tmp_path, "keep", 2.0)]], ["rm"], []
    ) == [[(tmp_path, "keep", 2.0)]]
