# -*- coding: utf-8 -*-
"""Test Grid G3 Fast L1 consolidati: C-031..C-040, C-064, C-084, C-085."""

from __future__ import annotations

import ast
import asyncio  # noqa: F401
import contextlib
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

import _internal.nk_common as nkc
import _internal.nk_session_bootstrap as fc
import _internal.nk_session_handoff as nsh_pkg
from _internal import ast_repo_mapper as am, nk_mission_hub as mh, sbfl_pytest_bridge as sm
from _internal.ast_repo_mapper import (
    EdgeType,
    GraduatedSkillAdapter,
    SymbolEdge,
    SymbolGraph,
    SymbolNode,
    SymbolType,
    estimate_tokens,
    generator as gen,
    ranking_and_slicing as rs,
)
from _internal.ast_repo_mapper.symbol_extractor import PolyglotExtractor, SymbolExtractor
from _internal.external_project_scaffolder import templates as sc_tpl
from _internal.memory_3tier_engine import engine_core as m3_ec, storage_and_capsule as m3_sc
from _internal.nk_common import VERSION as NK_VERSION, epistemic_firewall_rules as efw
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_mission_hub import contracts as mh_ct, ledger_and_blackboard as mh_lb
from _internal.nk_session_bootstrap import (
    bootstrap as bs,
    constants as ch,
    handoff_verify as hv,
    preflight as pf,
    preflight_ssot as sg,
    resilience_tail as rt,
    wal_hygiene as wh,
)
from _internal.nk_session_handoff import (
    cli as hcli,
    cli_helpers as hch,
    constants as hc,
    ecosystem_scanner as eco,
    handoff_engine as he,
    registry_core as rc,
    registry_taxonomy as tax,
    session_state as ss,
)
from _internal.sbfl_pytest_bridge import matrix_engine as sbfl_cm
from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]

_BAD_CACHE_SAMPLES: Tuple[Tuple[str, Any], ...] = (
    ("timestamp_epoch", None),
    ("timestamp_epoch", True),
    ("timestamp_epoch", "bad"),
    ("timestamp_epoch", float("nan")),
    ("timestamp_epoch", float("inf")),
    ("timestamp_epoch", float("-inf")),
)

_FP_INVALID_OVERRIDES: Tuple[Dict[str, Any], ...] = (
    {"root_hygiene_violations": ["x.py"]},
    {"explicit_prompt_used": True},
    {"root_mtime": 99.0},
    {"staging_mtime": 99.0},
    {"conversation_id": "other"},
)

_WAL_CORRUPT_CASES: Tuple[Tuple[str, str], ...] = (
    ("missing_w", "CORRUPTED"),
    ("bad_utf", "CORRUPTED"),
    ("empty_w", "CORRUPTED"),
    ("list_w", "CORRUPTED"),
)
_WAL_JSONL_CASES: Tuple[Tuple[str, str], ...] = (
    ("jl_c", "COMMITTED"),
    ("jl_p", "VALID_PENDING"),
    ("jl_bad", "CORRUPTED"),
    ("blank_w", "CORRUPTED"),
)

_WAL_TARGET_CASES: Tuple[Tuple[str, bool], ...] = (
    ("jl_p", True),
    ("t_out", False),
    ("t_empty", False),
    ("t_list", False),
    ("bad_tgt", False),
)

_TRAFFIC_LIGHT_CASES: Tuple[Tuple[Any, Any, str, Any, str], ...] = (
    (10, 1000, "flash", None, "GREEN"),
    (170, 1000, "generation", 100, "WARN"),
    (300, 1000, "neon", 260_000, "RED"),
    (10, 1000, "generation", 490_000, "RED"),
    (True, False, "unknown", -1, "GREEN"),
)

_COMPACTION_LINE_CASES: Tuple[Tuple[bytes, bool], ...] = (
    (b"not-json", False),
    (b"[1, 2]", False),
    (json.dumps({"summary": "compaction"}).encode("utf-8"), False),
)

_COERCE_HOOK_CASES: Tuple[Tuple[Any, Any], ...] = (
    (0, 0),
    (-1, -9),
)

_HOOK_CID_CASES: Tuple[Tuple[str, str], ...] = (
    ("probe_cid1.jsonl", "cid1"),
    ("probe_abcdef.txt", ""),
    ("other_abcdef.jsonl", ""),
)

_CACHE_PAIR_CASES: Tuple[Tuple[Dict[str, Any], Tuple[Any, Any]], ...] = (
    ({"input_tokens": 100, "cache_read_tokens": 20}, (100, 20)),
    ({"promptTokenCount": True}, (None, None)),
    ({"promptTokenCount": 50, "cache_read_input_tokens": 10}, (50, 10)),
    ({"cachedContentTokenCount": 12}, (None, 12)),
)

_REC_CTX_CASES: Tuple[Tuple[Dict[str, Any], Tuple[int, ...]], ...] = (
    ({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}}, (1000, 500, 1500)),
    ({"context_window": {"input_tokens": 200, "cache_read_tokens": 40}}, (200, 40, 240)),
    ({"usageMetadata": {"promptTokenCount": 310_000, "cachedContentTokenCount": 20_000}}, (310_000, 20_000, 310_000)),
)

_LEGACY_T12_CASES: Tuple[Tuple[str, str, bool, bool, str], ...] = (
    ("legacy payload", "prompt_text", False, False, "BAD_T12"),
    ("# [NK-HANDOFF-V2] spoof", "prompt", True, False, "INVALID_OR_SPOOFED_V2_ENVELOPE"),
    ("sha-256: bad", "prompt", True, False, "MALFORMED_SHA256"),
    ("clean", "prompt", True, True, "FIREWALL_VIOLATION"),
    ("### STATO\nEsegui subito pytest!", "prompt", True, False, "T12_IMPERATIVE_OR_AP_VIOLATION"),
)

_EMPTY_FW = lambda _c, **_k: ([], {})
_FAIL_FW = lambda _c, **_k: ([{"rule": "FW"}], {})

_GC_REMOVED_EXPECTED: Tuple[Tuple[str, List[str]], ...] = (
    ("diagnostics_removed", ["old_trace.log"]),
    ("base_cache_removed", ["deaddeadbeef"]),
    ("journals_removed", ["nk_2pc_journal_empty1"]),
    ("lanes_removed", ["inactive_empty"]),
)

_MAP_RSI_CASES: Tuple[Tuple[str, str], ...] = (
    ("ROLLED_BACK_X", "ROLLED_BACK"),
    ("ABORT_X", "ABORTED_OSCILLATION"),
    ("UNK_ST", "REFINING"),
)

_AGENT_META_CASES: Tuple[Tuple[str, Tuple[bool, bool, bool, List[str]]], ...] = (
    ("---\nname: A1\ndomain_id: DOM-01\nenable_write_tools: false\nenable_mcp_tools: 1\ntools:\n  - read_file\n  - edit_file\n---\n", (True, False, True, ["read_file", "edit_file"])),
    ("---\nname: A2\ntools: [\n  read_file,\n  define_subagent\n]\n---\n", (False, True, False, ["read_file", "define_subagent"])),
    ("---\nname: A3\nenable_write_tools: true\ntools: read_file, run_command\n---\n", (True, False, False, ["read_file", "run_command"])),
    ("---\nname: A4\ntools:\n---\n", (False, False, False, [])),
)

_SUBAGENT_RESOLVE_CASES: Tuple[Tuple[str, str, Any, str], ...] = (
    ("Any", "DOM-04", None, "NK-RSI-Auditor"),
    ("X", "DOM-02", {"native_subagent": "Custom"}, "Custom"),
    ("NK-Oracle-Evaluator", "DOM-03", "invalid", "NK-RSI-Auditor"),
    ("X", "DOM-02", {}, "NK-Specifier-Agent"),
)

_STAMP_VALID_CASES: Tuple[Tuple[str, str, str, int, bool], ...] = (
    ("cur_m", "cur_s", "", 0, False),
    ("cur_m", "float_s", "cur_h", 0, False),
    ("old_ns", "cur_s", "cur_h", 1, True),
)


def _setup_ws_base(base: Path, *, with_anchor: bool = False) -> Path:
    ws = base / "ws"
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    baseline = {
        "_version": "1.0.0-Generation",
        "metrics": {"skills_audited": 6, "crv_macro_phases": 4, "unit_tests_total": {"value": 1}, "unit_tests_pass_pct": {"value": 100.0}},
    }
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    if with_anchor:
        (ws / "nk_tracking" / "anchor").mkdir(parents=True, exist_ok=True)
        (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"event":"INIT"}\n', encoding="utf-8")
    return ws


def _make_sg_chk(ws: Path, **extra: Any) -> SimpleNamespace:
    chk = SimpleNamespace(
        workspace_root=ws,
        baseline_file=ws / "nk_tracking" / "quality_baseline.json",
        _last_tombstone_error=None,
        _tombstone_errors=[],
        _get_expected_skills_count=lambda: sg.get_expected_skills_count(ws),
        _resolve_overlay_file=lambda rel: sg.resolve_overlay_file(ws, rel),
        **extra,
    )
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    return chk


@pytest.fixture
def bootstrap_ws(tmp_path: Path) -> Path:
    return _setup_ws_base(tmp_path)


@pytest.fixture(scope="module")
def bootstrap_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _setup_ws_base(tmp_path_factory.mktemp("boot_ws"))


@pytest.fixture
def root_hygiene_ws(tmp_path: Path) -> Path:
    ws = _setup_ws_base(tmp_path / "rh_root")
    (ws / ".wal").mkdir()
    (ws / ".wal" / "active.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    (ws / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "L1" / "draft.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "keep.txt").write_text("k", encoding="utf-8")
    (ws / ".hidden_file").write_text("x", encoding="utf-8")
    (ws / "quality_baseline.json.bak").write_text("x", encoding="utf-8")
    old_t = time.time() - 120.0
    for name in ("orphan.tmp", "old.bak"):
        f = ws / name
        f.write_text("x", encoding="utf-8")
        os.utime(f, (old_t, old_t))
    return ws


@pytest.fixture
def wal_states_ws(tmp_path: Path) -> SimpleNamespace:
    ws = _setup_ws_base(tmp_path / "wal_s")
    wal_dir = ws / ".wal"
    (wal_dir / "quarantine").mkdir(parents=True)
    bad_utf, empty_w, list_w = wal_dir / "bad_utf.wal", wal_dir / "empty.wal", wal_dir / "list.wal"
    bad_utf.write_bytes(b"\xff\xfe")
    empty_w.write_text("   \n", encoding="utf-8")
    list_w.write_text("[1, 2]", encoding="utf-8")
    jl_c, jl_p, jl_bad = wal_dir / "committed.wal", wal_dir / "pending.wal", wal_dir / "jl_bad.wal"
    jl_c.write_text('{"state":"PENDING"}\n\n{"state":"COMMITTED"}\n', encoding="utf-8")
    jl_p.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}) + "\n", encoding="utf-8")
    jl_bad.write_text('{"state":"PENDING"}\n[1,2]\n', encoding="utf-8")
    t_out, t_empty, t_list = tmp_path / "out.wal", tmp_path / "empty_t.wal", tmp_path / "list_t.wal"
    t_out.write_text(json.dumps({"target_path": str(tmp_path / "elsewhere.py")}), encoding="utf-8")
    t_empty.write_text('{"target_path":""}', encoding="utf-8")
    t_list.write_text("[]", encoding="utf-8")
    (wal_dir / "quarantine" / "dup.wal").write_text("old", encoding="utf-8")
    bad1 = wal_dir / "dup.wal"
    bad1.write_text("{bad1", encoding="utf-8")
    blank_w, bad_tgt = tmp_path / "blank.wal", tmp_path / "bad_tgt.wal"
    blank_w.write_text("\n  \n", encoding="utf-8")
    bad_tgt.write_text("{bad", encoding="utf-8")
    empty_c, bad_c = tmp_path / "ec.wal", tmp_path / "bc.wal"
    empty_c.write_text("", encoding="utf-8")
    bad_c.write_text('{"state":"COMMITTED"}\n{bad\n', encoding="utf-8")
    rm_f = tmp_path / "rm_q.wal"
    rm_f.write_text("x", encoding="utf-8")
    q_file = tmp_path / "q_not_a_dir"
    q_file.write_text("x", encoding="utf-8")
    return SimpleNamespace(
        ws=ws, wal_dir=wal_dir, missing_w=tmp_path / "missing.wal", bad_utf=bad_utf,
        empty_w=empty_w, list_w=list_w, jl_c=jl_c, jl_p=jl_p, jl_bad=jl_bad,
        t_out=t_out, t_empty=t_empty, t_list=t_list, bad1=bad1, blank_w=blank_w,
        bad_tgt=bad_tgt, empty_c=empty_c, bad_c=bad_c, rm_f=rm_f, q_file=q_file,
    )


@pytest.fixture
def wal_purge_ws(tmp_path: Path, isolated_nk_env: Path) -> SimpleNamespace:
    pf_ws = tmp_path / "pf_ws"
    (pf_ws / "nk_tracking" / "handoff" / "stashes").mkdir(parents=True)
    sim_tmp = isolated_nk_env / "nk_sys_tmp"
    bucket = sim_tmp / "nk_2pc_wal" / "custom_bucket"
    bucket.mkdir(parents=True, exist_ok=True)
    (sim_tmp / "nk_2pc_wal" / "quarantine").mkdir(parents=True, exist_ok=True)
    tmp_wal = pf_ws / ".wal" / "draft.wal_tmp"
    tmp_wal.parent.mkdir(parents=True, exist_ok=True)
    tmp_wal.write_text("tmp", encoding="utf-8")
    (pf_ws / ".wal" / "quarantine").mkdir(exist_ok=True)
    (pf_ws / ".wal" / "quarantine" / "q.wal").write_text("{bad", encoding="utf-8")
    ext_wal = bucket / "ext.wal"
    ext_wal.write_text(json.dumps({"state": "PENDING", "target_path": str(pf_ws / "scripts" / "x.py")}), encoding="utf-8")
    old_t = time.time() - 120.0
    os.utime(tmp_wal, (old_t, old_t))
    os.utime(ext_wal, (old_t, old_t))
    fparent = tmp_path / "file_as_dir"
    fparent.write_text("x", encoding="utf-8")
    stamp_d = tmp_path / "gc_stamp"
    stamp_d.mkdir()
    (stamp_d / pf._PERIODIC_TEMP_GC_STAMP).write_text("{}", encoding="utf-8")
    return SimpleNamespace(pf_ws=pf_ws, fparent=fparent, stamp_d=stamp_d)


@pytest.fixture
def tail_scan_ws(tmp_path: Path) -> SimpleNamespace:
    tf = tmp_path / "t.jsonl"
    tf.write_bytes(b'{"type":"USER_INPUT"}\n')
    sz1 = tf.stat().st_size
    tr = tmp_path / "tr_d.jsonl"
    tr.write_bytes(b'{"type":"USER_INPUT","content":"uno"}\n')
    sz_d = tr.stat().st_size
    tr.write_bytes(b'{"type":"USER_INPUT","content":"uno"}\n{"type":"AGENT"}\n')
    home = tmp_path / "home"
    cid_tr = home / ".gemini" / "antigravity" / "brain" / "cid_td" / ".system_generated" / "logs" / "transcript.jsonl"
    cid_tr.parent.mkdir(parents=True)
    cid_tr.write_bytes(b'{"type":"USER_INPUT","content":"ultimo prompt"}\n')
    empty_tr = tmp_path / "empty_sc.jsonl"
    empty_tr.write_bytes(b"")
    rec_tr = tmp_path / "rec_rt.jsonl"
    rec_tr.write_bytes(b'{"type":"USER_INPUT"}\n')
    return SimpleNamespace(tf=tf, sz1=sz1, tr=tr, sz_d=sz_d, home=home, cid_tr=cid_tr, empty_tr=empty_tr, rec_tr=rec_tr)


@pytest.fixture
def handoff_io_ws(tmp_path: Path) -> SimpleNamespace:
    hub, proj = tmp_path / "NK_Hub", tmp_path / "Proj"
    ext_root = tmp_path / "NK_External_Projects"
    ext_app, online = ext_root / "app1", tmp_path / "NK Proget" / "Online" / "app1"
    for d in (hub, proj / "nk_tracking" / "anchor", ext_app, online):
        d.mkdir(parents=True, exist_ok=True)
    anc = proj / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    (proj / "mod.py").write_text("x = 1\n", encoding="utf-8")
    hf, tp = tmp_path / "handoff.md", tmp_path / "tr.jsonl"
    hf.write_text("envelope", encoding="utf-8")
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "[NK-ANCHOR:ok]"}) + "\n", encoding="utf-8")
    fb = tmp_path / "nk_tracking" / "handoff" / "next_session_prompt.md"
    fb.parent.mkdir(parents=True)
    tr_ws, tr_pl, tr_pa = tmp_path / "tws.jsonl", tmp_path / "tpl.jsonl", tmp_path / "tpa.jsonl"
    tr_ws.write_text(json.dumps({"type": "USER_INPUT", "content": "   "}) + "\n", encoding="utf-8")
    tr_pl.write_text(json.dumps({"type": "USER_INPUT", "content": "plain hello"}) + "\n", encoding="utf-8")
    tr_pa.write_text(json.dumps({"type": "USER_INPUT", "content": "PASSIVE_SESSION_STATE_HANDOFF ok"}) + "\n", encoding="utf-8")
    sess_anc = tmp_path / "nk_tracking" / "sessions" / "cid1" / "session_anchor.jsonl"
    sess_anc.parent.mkdir(parents=True)
    sess_anc.write_text("[1, 2]\n", encoding="utf-8")
    return SimpleNamespace(
        hub=hub, proj=proj, ext_root=ext_root, ext_app=ext_app, online=online, anc=anc,
        hf=hf, tp=tp, fb=fb, tr_ws=tr_ws, tr_pl=tr_pl, tr_pa=tr_pa, sess_anc=sess_anc,
    )


@pytest.fixture
def gc_and_retention_ws(tmp_path: Path) -> SimpleNamespace:
    hub = tmp_path / "hub"
    (hub / "nk_tracking" / "anchor").mkdir(parents=True)
    (hub / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"event": "INIT"}\n', encoding="utf-8")
    (hub / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": "1.0.0-Generation", "metrics": {"skills_audited": 6, "crv_macro_phases": 4, "unit_tests_pass_pct": 100.0}}), encoding="utf-8")
    (hub / ".sandbox_tmp").mkdir()
    (hub / ".wal").mkdir()
    stale = hub / ".wal" / "stale.wal"
    stale.write_text('{"state": "PENDING"}', encoding="utf-8")
    old_ts = time.time() - 7200.0
    os.utime(stale, (old_ts, old_ts))
    (hub / ".wal" / "ok.wal").write_text('{"state": "COMMITTED"}', encoding="utf-8")
    ret_ws = tmp_path / "ret_ws"
    rep = ret_ws / "nk_tracking" / "reports_and_briefs"
    (rep / "sub").mkdir(parents=True)
    (ret_ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (ret_ws / "nk_tracking" / "anchor" / "session_anchor.jsonl.bak_1").write_text("bak\n", encoding="utf-8")
    (rep / "FORENSIC_INSPECTOR_01.md").write_text("tmp\n", encoding="utf-8")
    (rep / "sub" / "TAS_Report_20260101_01.json").write_text("{}", encoding="utf-8")
    for idx in range(4):
        ib = rep / f"IB-20260101-{idx}.md"
        ib.write_text(f"# IB {idx}\n", encoding="utf-8")
        os.utime(ib, (old_ts + idx * 10.0, old_ts + idx * 10.0))
    return SimpleNamespace(hub=hub, stale=stale, ret_ws=ret_ws, rep=rep)


@pytest.fixture
def gc_temp_ws(tmp_path: Path) -> SimpleNamespace:
    old_ts = time.time() - 7200.0
    ws_gc = tmp_path / "ws_gc"
    ws_gc.mkdir()
    gc_tmp = tmp_path / "gc_tmp_isolated"
    h12 = repo_path_hash12(ws_gc)
    diag, base_c = gc_tmp / "nk_diagnostics", gc_tmp / "nk_nvme_base_cache"
    diag.mkdir(parents=True, exist_ok=True)
    (base_c / h12).mkdir(parents=True, exist_ok=True)
    (base_c / "deaddeadbeef").mkdir(parents=True, exist_ok=True)
    (gc_tmp / "nk_2pc_journal_empty1" / "active_batches").mkdir(parents=True, exist_ok=True)
    (gc_tmp / "nk_2pc_journal_busy1" / "active_batches").mkdir(parents=True, exist_ok=True)
    (gc_tmp / "nk_2pc_journal_busy1" / "active_batches" / "b1.json").write_text("{}", encoding="utf-8")
    (ws_gc / ".staging" / "lanes" / "inactive_empty").mkdir(parents=True)
    (ws_gc / ".staging" / "lanes" / "inactive_empty" / ".gitkeep").write_text("", encoding="utf-8")
    (ws_gc / ".staging" / "lanes" / "inactive_dirty").mkdir(parents=True)
    (ws_gc / ".staging" / "lanes" / "inactive_dirty" / "x.py").write_text("x=1\n", encoding="utf-8")
    for name in ("pytest_shard_timings.json", "pytest_iso_last.json", f"repo_map_cache_{h12}.json", "old_trace.log"):
        f = diag / name
        f.write_text("{}", encoding="utf-8")
        os.utime(f, (old_ts, old_ts))
    os.utime(base_c / h12, (old_ts, old_ts))
    os.utime(base_c / "deaddeadbeef", (old_ts, old_ts))
    wb = gc_tmp / "nk_2pc_wal" / "stale_bkt"
    wb.mkdir(parents=True, exist_ok=True)
    (wb / "c.wal").write_text('{"state":"COMMITTED"}', encoding="utf-8")
    os.utime(wb / "c.wal", (old_ts, old_ts))
    os.utime(wb, (old_ts, old_ts))
    hk = gc_tmp / "nk_hooks"
    hk.mkdir(parents=True, exist_ok=True)
    (hk / "old_hook.tmp").write_text("x", encoding="utf-8")
    os.utime(hk / "old_hook.tmp", (old_ts, old_ts))
    ors = gc_tmp / "nk_canary_preswap" / "old_dir"
    ors.mkdir(parents=True, exist_ok=True)
    os.utime(ors, (old_ts, old_ts))
    return SimpleNamespace(ws_gc=ws_gc, gc_tmp=gc_tmp, h12=h12, diag=diag, base_c=base_c)


@pytest.fixture
def overlay_rules_ws(tmp_path: Path) -> SimpleNamespace:
    ws = tmp_path / "ov_ws"
    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / ".agents" / "skills" / "keep.md").write_text("k", encoding="utf-8")
    (ws / ".agents" / "skills" / "del.md").write_text("d", encoding="utf-8")
    (ws / ".agents" / "__pycache__").mkdir()
    (ws / ".agents" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (ws / ".agents" / "rules").mkdir()
    (ws / ".agents" / "rules" / "r.md").write_text("Ref [RULE-77] [RULE-*] [RULE-XX]\n", encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text("no ver\n", encoding="utf-8")
    (ws / ".staging" / ".agents" / "skills").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "keep.md").write_text("staged", encoding="utf-8")
    (ws / ".staging" / ".agents" / ".pytest_cache").mkdir()
    (ws / ".staging" / ".agents" / ".pytest_cache" / "c.txt").write_text("c", encoding="utf-8")
    del_f = ws / ".staging" / ".deleted_files.json"
    del_f.write_text(json.dumps([".agents/skills/del.md"]), encoding="utf-8")
    return SimpleNamespace(ws=ws, del_f=del_f)


@pytest.fixture
def registry_hub_ws(tmp_path: Path) -> Path:
    hub = tmp_path / "hub"
    sk_dir = hub / ".agents" / "skills" / "NK-Builder-Skill"
    sk_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text(
        '---\nname: "NK-Builder-Skill"\nversion: "1.0.0-Generation"\n'
        'domain_id: "DOM-03"\ntools: [read_file]\nenable_mcp_tools: false\n---\n# Builder\n',
        encoding="utf-8",
    )
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "sample_tool.py").write_text('"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 1\n', encoding="utf-8")
    (hub / "nk_genome").mkdir(parents=True, exist_ok=True)
    return hub


@pytest.fixture
def handoff_eco_ws(tmp_path: Path) -> SimpleNamespace:
    bad_lat = tmp_path / "lat_d" / "session_handoff_latest.json"
    bad_lat.parent.mkdir()
    bad_lat.write_text("{bad", encoding="utf-8")
    cc_ws = _setup_ws_base(tmp_path / "cc_ws")
    loc_app = tmp_path / "NK Proget" / "Locale" / "MyApp"
    loc_app.mkdir(parents=True)
    (tmp_path / "NK_External_Projects" / "PlainDir").mkdir(parents=True)
    hub_n = tmp_path / "NK_Hub"
    (hub_n / "scripts").mkdir(parents=True)
    fg_b, fg_l, fg_i, fg_e = tmp_path / "fb.json", tmp_path / "fl.json", tmp_path / "fi.json", tmp_path / "fe.json"
    fg_b.write_text("{bad", encoding="utf-8")
    fg_l.write_text("[]", encoding="utf-8")
    fg_i.write_text('{"created_at":"2026-01-01T00:00:00Z"}', encoding="utf-8")
    fg_e.write_text("{}", encoding="utf-8")
    diff_ws = tmp_path / "diff_ws"
    (diff_ws / ".staging").mkdir(parents=True)
    (diff_ws / ".staging" / "f.py").write_text("x = 2\n", encoding="utf-8")
    (diff_ws / "f.py").write_text("x = 1\n", encoding="utf-8")
    he_ws = tmp_path / "he_ws"
    (he_ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (he_ws / "nk_tracking" / "handoff").mkdir(parents=True)
    (he_ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{bad\n{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"NK-GEN-2.0","timestamp":0}\n', encoding="utf-8")
    (he_ws / "nk_tracking" / "handoff" / "session_handoff_latest.json").write_text("{bad", encoding="utf-8")
    return SimpleNamespace(bad_lat=bad_lat, cc_ws=cc_ws, loc_app=loc_app, hub_n=hub_n, fgs=(fg_b, fg_l, fg_i, fg_e), diff_ws=diff_ws, he_ws=he_ws)


@pytest.fixture
def shard_manifests(tmp_path: Path) -> SimpleNamespace:
    ws, gcfg = tmp_path / "reg_ws", tmp_path / "reg_ws" / "gcfg"
    (gcfg / "skills" / "data-autocleaning").mkdir(parents=True)
    (gcfg / "skills" / "data-autocleaning" / "SKILL.md").write_text("# GCP\n", encoding="utf-8")
    (gcfg / "plugins" / "science" / "skills" / "sci").mkdir(parents=True)
    (gcfg / "plugins" / "science" / "skills" / "sci" / "SKILL.md").write_text("# Sci\n", encoding="utf-8")
    (gcfg / "plugins" / "science" / "plugin.json").write_text('{"name":"science"}', encoding="utf-8")
    (gcfg / "config.json").write_text('{"plugins":{"science":{"enabled":false}}}', encoding="utf-8")
    domains = {f"DOM-0{i}": {"name": f"DOMAIN_NAME_ALPHA_0{i}", "primary_skill": "NK-Skill-Example-00", "keywords": ["k"]} for i in range(1, 6)}
    all_skills = {f"NK-Skill-Example-{i:02d}": {"domain_id": "DOM-02", "tools": [], "sha256": "0" * 64} for i in range(11)}
    near_scripts = {f"nk_sample_worker_module_{i:02d}.py": {"domain_id": "DOM-03", "classes": [], "cli_flags": [], "sha256": "1" * 64} for i in range(44)}
    full_manifest: Dict[str, Any] = {"version": "1.0.0-Generation", "generated_at": "2026-12-02T00:00:00Z", "summary": {"total_domains": 5, "total_skills": 11, "total_scripts": 44}, "domains": domains, "skills_index": all_skills, "scripts_index": near_scripts}
    bad_slim: Dict[str, Any] = {"version": "1.0.0-Generation", "generated_at": "2026-12-02T00:00:00Z", "shards": {f"DOM-0{i}": f"shards/DOM-0{i}.json" for i in range(7)}, "domains": domains, "skills_index": all_skills, "scripts_index": {f"very_long_script_module_name_{i:03d}.py": {"domain_id": "DOM-03"} for i in range(200)}, "intent_dispatch_table": {}, "global_hygiene_profile": {}}
    return SimpleNamespace(ws=ws, gcfg=gcfg, full_manifest=full_manifest, bad_slim=bad_slim)


@pytest.fixture(scope="module")
def rich_render_graph() -> SymbolGraph:
    g = SymbolGraph()
    for i in range(13):
        mod = f"scripts/mod_{i}.py"
        cls_id = f"{mod}:Cls{i}"
        g.add_node(SymbolNode(id=cls_id, name=f"Cls{i}", symbol_type=SymbolType.CLASS, module_path=mod, line_start=1, line_end=10, signature=f"class Cls{i}:"))
        for m_idx in range(10 if i == 0 else 1):
            g.add_node(SymbolNode(id=f"{cls_id}.m{m_idx}", name=f"_m{m_idx}" if m_idx % 2 else f"pub{m_idx}", symbol_type=SymbolType.METHOD, module_path=mod, parent_id=cls_id, line_start=2 + m_idx, line_end=2 + m_idx, signature=f"def m{m_idx}(self):"))
    g.add_node(SymbolNode(id="src/const.py:C1", name="C1", symbol_type=SymbolType.CONSTANT, module_path="src/const.py", line_start=1, line_end=1, signature="C1 = 1"))
    g.add_node(SymbolNode(id="src/empty.py:EmptyCls", name="EmptyCls", symbol_type=SymbolType.CLASS, module_path="src/empty.py", line_start=1, line_end=1))
    g.add_node(SymbolNode(id="src/empty.py:EmptyCls.K", name="K", symbol_type=SymbolType.CONSTANT, module_path="src/empty.py", parent_id="src/empty.py:EmptyCls", line_start=2, line_end=2))
    for f_idx in range(10):
        g.add_node(SymbolNode(id=f"src/fns.py:fn{f_idx}", name=f"_fn{f_idx}" if f_idx < 3 else f"fn{f_idx}", symbol_type=SymbolType.FUNCTION, module_path="src/fns.py", line_start=1 + f_idx, line_end=1 + f_idx))
    g.add_node(SymbolNode(id="tests/test_sample.py:test_x", name="test_x", symbol_type=SymbolType.FUNCTION, module_path="tests/test_sample.py", line_start=1, line_end=2))
    return g


@pytest.fixture
def racy_facade_ws(tmp_path: Path) -> SimpleNamespace:
    ws = tmp_path / "racy_ws"
    pkg = ws / "scripts" / "_internal" / "racy_pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    dep_file = pkg / "dep.py"
    dep_file.write_text("def dep_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
    fac = ws / "scripts" / "racy_facade.py"
    fac.write_text('_LAZY_EXPORT_MAP = {"dep_alpha": ("_internal.racy_pkg.dep", "dep_alpha")}\n', encoding="utf-8", newline="\n")
    top_file = ws / "scripts" / "top_mod.py"
    top_file.write_text("def top_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
    (ws / "scripts" / "caller.py").write_text("from racy_facade import dep_alpha\ndef invoke_d() -> int:\n    return dep_alpha()\n", encoding="utf-8")
    ws_e = tmp_path / "gen_edge"
    epkg = ws_e / "scripts" / "_internal" / "epkg"
    epkg.mkdir(parents=True)
    (epkg / "__init__.py").write_text("", encoding="utf-8")
    (epkg / "leaf.py").write_text("def leaf_a() -> int:\n    return 1\ndef leaf_b() -> int:\n    return 2\n", encoding="utf-8")
    (epkg / "mid.py").write_text("from .leaf import leaf_a\nfrom _internal.missing_sub import ghost\n_LAZY_EXPORT_MAP = {'leaf_b': ('_internal.epkg.leaf', 'leaf_b')}\n", encoding="utf-8")
    fac_e = ws_e / "scripts" / "fac_edge.py"
    fac_e.write_text("from _internal.epkg.mid import leaf_a, leaf_b, nonexist\nfrom _internal.epkg.leaf import leaf_a\n", encoding="utf-8")
    (ws_e / ".staging").mkdir()
    (ws_e / ".staging" / "readme.md").write_text("hi\n", encoding="utf-8")
    (ws_e / "scripts" / "ui.tsx").write_text("export function Btn() { return null; }\nexport const App = () => (<Btn />);\n", encoding="utf-8")
    return SimpleNamespace(ws=ws, dep_file=dep_file, fac=fac, top_file=top_file, ws_e=ws_e, fac_e=fac_e)


@pytest.fixture
def subgraph_ws(tmp_path: Path) -> SimpleNamespace:
    ws_st = tmp_path / "gen_stg_only"
    (ws_st / ".staging" / "scripts").mkdir(parents=True)
    (ws_st / ".staging" / "scripts" / "stg_dep.py").write_text("def shared_fn() -> int:\n    return 7\n", encoding="utf-8")
    (ws_st / ".staging" / "scripts" / "stg_only.py").write_text("from stg_dep import shared_fn\ndef stg_only_sym() -> int:\n    return shared_fn()\n", encoding="utf-8")
    ws_l = tmp_path / "staging_lanes_ws"
    (ws_l / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws_l / ".staging" / "src" / "lanes").mkdir(parents=True)
    (ws_l / ".staging" / "app" / "lanes").mkdir(parents=True)
    (ws_l / ".staging" / "lanes" / "L1" / "nested.py").write_text("def lane_nested_fn() -> int:\n    return 1\n", encoding="utf-8")
    (ws_l / ".staging" / "src" / "lanes" / "bar.py").write_text("def src_lanes_fn() -> int:\n    return 2\n", encoding="utf-8")
    (ws_l / ".staging" / "app" / "lanes" / "baz.py").write_text("def app_lanes_fn() -> int:\n    return 3\n", encoding="utf-8")
    ws_p = tmp_path / "sub_poly"
    (ws_p / "src").mkdir(parents=True)
    (ws_p / "scripts").mkdir(parents=True)
    (ws_p / "src" / "app.ts").write_text("export function tsHelper() { return 1; }\nexport function tsCaller() { return tsHelper(); }\n", encoding="utf-8")
    (ws_p / "scripts" / "svc.py").write_text("class Svc:\n    def run_task(self) -> int:\n        return ext_unknown()\n", encoding="utf-8")
    return SimpleNamespace(ws_st=ws_st, ws_l=ws_l, ws_p=ws_p)


@pytest.fixture
def mission_hub_ws(tmp_path: Path) -> SimpleNamespace:
    n_a = mh.DAGNodeV1(node_id="a", title="A", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("./src/a.py",))
    n_b = mh.DAGNodeV1(node_id="b", title="B", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", depends_on=("a",), declared_write_set=("src/b.py",))
    br_ok = mh.MissionBriefV1(mission_id="mh-cli-1", goal="Goal", nodes=(n_a, n_b), effort_regime="R2")
    br_r1 = mh.MissionBriefV1(
        mission_id="mh-r1", goal="G", effort_regime="R1",
        nodes=(
            mh.DAGNodeV1(node_id="p1", title="P1", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("src/a",)),
            mh.DAGNodeV1(node_id="p2", title="P2", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("src",)),
        ),
    )
    repo = tmp_path / "repo_led"
    repo.mkdir()
    br_led = mh.MissionBriefV1(mission_id="mh-led-1", goal="G", nodes=(n_a, n_b))
    return SimpleNamespace(n_a=n_a, n_b=n_b, br_ok=br_ok, br_r1=br_r1, repo=repo, br_led=br_led)


def test_c031_bootstrap_isolation_wal_and_fast_stat(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-064] Verifica root isolation, WAL hygiene, TTL fast-stat e immutabilita cache."""
    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_ws_base(tmp_path)
    rogue = ws / "rogue_root.py"
    rogue.write_text("x = 1\n", encoding="utf-8")
    iso_bad = mod.verify_project_isolation(ws)
    rogue.unlink()
    wal_dir = ws / ".wal"
    wal_dir.mkdir()
    (wal_dir / "corrupt.wal").write_text("{broken", encoding="utf-8")
    stale_wal = wal_dir / "stale.wal"
    stale_wal.write_text('{"state": "PENDING"}', encoding="utf-8")
    old_ts = time.time() - 120.0
    os.utime(stale_wal, (old_ts, old_ts))
    (wal_dir / "committed.wal").write_text('{"state": "COMMITTED"}', encoding="utf-8")
    wal_res = mod.enforce_wal_hygiene(workspace_root=ws, ttl_seconds=60.0)
    boot1 = mod.run_bootstrap(workspace_root=ws, fast_stat=True, conversation_id="g3_c031")
    boot2 = mod.run_bootstrap(workspace_root=ws, fast_stat=True, conversation_id="g3_c031")
    inv = mod.verify_fast_stat_invariant(workspace_root=ws, conversation_id="g3_c031")
    boot_imm = mod.NKSessionBootstrap(workspace_root=ws)
    boot_imm.run_bootstrap()
    snap_before = boot_imm._MEMORY_CACHE[boot_imm._cache_mem_key]
    snap_before["duration_ms"] = -999.0
    r_imm2 = boot_imm.run_bootstrap()
    ((isolated_nk_env / "nk_hooks_env") / "probe_cid_live.jsonl").write_text("{}", encoding="utf-8")

    assert (iso_bad["passed"], "rogue_root.py" in iso_bad["violations"], mod.verify_project_isolation(ws)["passed"]) == (False, True, True)
    assert (wal_res["passed"], wal_res["corrupted_wals_quarantined"], wal_res["stale_wals_purged"], (wal_dir / "committed.wal").is_file()) == (True, 1, 1, True)
    assert (boot1["status"], boot2["checks"]["fast_stat"]["status"], inv["fast_pass_eligible"], inv["ttl_seconds"]) == ("PASS", "PASS", True, 900.0)
    assert (r_imm2["status"], boot_imm._MEMORY_CACHE[boot_imm._cache_mem_key] is not snap_before) == ("PASS", True)
    assert mod.NKSessionBootstrap._resolve_bootstrap_cache_paths(ws, "cid_a")[0] == f"{ws}::cid_a"
    assert mod.NKSessionBootstrap._infer_active_conversation_id(60.0) == "cid_live"


def _make_posix_flock_seq_ns() -> SimpleNamespace:
    it = iter((None, None, BlockingIOError("busy"), PermissionError("denied")))
    def _flock(_fd: int, _op: int) -> None:
        if (item := next(it)) is not None:
            raise item
    return SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=_flock)


def test_c031_bootstrap_bad_cache_and_fast_pass_edges(
    bootstrap_mod_ws: Path, tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][C-064] Verifica invalidazione cache corrotta, fast-pass deltas e hub root edges."""
    mod = load_nk_script_module("nk_session_bootstrap")
    boot_imm = mod.NKSessionBootstrap(workspace_root=bootstrap_mod_ws)
    ws_key, now = str(bootstrap_mod_ws), time.time()
    for field, bad_val in _BAD_CACHE_SAMPLES:
        payload = {"workspace_root": ws_key, "timestamp_epoch": now, "root_mtime": 1.0, field: bad_val}
        boot_imm.fast_cache_file.write_text(json.dumps(payload), encoding="utf-8")
        boot_imm._MEMORY_CACHE.pop(boot_imm._cache_mem_key, None)
        assert fc.is_cache_entry_valid(boot_imm, payload, ws_key, now=now) is False
        assert boot_imm._load_fast_cache() is None

    tp = tmp_path / "tp_sb.jsonl"
    tp.write_text('{"role":"user","text":"continua"}\n', encoding="utf-8")
    def _t10(*_a: Any) -> float:
        return 10.0
    def _t5(*_a: Any) -> float:
        return 5.0
    def _f_bool(*_a: Any, **_k: Any) -> bool:
        return False
    def _t_bool(*_a: Any, **_k: Any) -> bool:
        return True
    def _none_fn(*_a: Any, **_k: Any) -> Any:
        return None
    self_ext = SimpleNamespace(
        workspace_root=bootstrap_mod_ws, _get_root_mtime=_t10, _get_staging_mtime=_t5,
        _is_staging_dirty=_f_bool, _has_root_file_pollution_quick=_t_bool,
        _load_fast_cache=_none_fn, explicit_prompt=None, explicit_transcript_path=None, conversation_id="cid1",
    )
    base_c = {"timestamp_epoch": now, "status": "PASS", "root_hygiene_violations": [], "root_mtime": 10.0, "staging_mtime": 5.0, "conversation_id": "cid1", "last_transcript_path": "", "last_transcript_size": 0}
    assert fc.can_fast_pass(self_ext, {}) is False
    for ov in _FP_INVALID_OVERRIDES:
        assert fc.can_fast_pass(self_ext, {**base_c, **ov}) is False

    old_tp = tmp_path / "old_tp.jsonl"
    old_tp.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")
    os.utime(old_tp, (now - 5000.0, now - 5000.0))
    for p_arg, sz_ov in ((bootstrap_mod_ws / "miss.jsonl", 0), (tp, 9999), (tp, 0), (old_tp, 0)):
        assert fc._verify_tp_delta_window(p_arg, None, {**base_c, "last_transcript_size": sz_ov}, now, 60.0, 1000) is False
    with monkeypatch.context() as mp:
        mp.setattr(wh.sys, "platform", "linux")
        mp.setattr(wh._nk_mutex, "_fcntl", None)
        assert wh.try_acquire_2pc_mutex_nonblocking(bootstrap_mod_ws) == -1
        mp.setattr(wh._nk_mutex, "_fcntl", _make_posix_flock_seq_ns())
        h_px = wh.try_acquire_2pc_mutex_nonblocking(bootstrap_mod_ws)
        wh.release_2pc_mutex(h_px)
        h_busy = wh.try_acquire_2pc_mutex_nonblocking(bootstrap_mod_ws)
        h_err = wh.try_acquire_2pc_mutex_nonblocking(bootstrap_mod_ws)
    assert (wh._nk_mutex.is_win32_handle_valid(h_px), h_px not in wh._POSIX_2PC_HANDLES, h_busy, h_err) == (True, True, None, -1)


def test_c031_bootstrap_fast_pass_report_and_compaction(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][C-064] Verifica _try_fast_pass_report, compaction bytes e infer_active_conversation_id."""
    old_tp = tmp_path / "old_tp.jsonl"
    old_tp.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    (hub / "src_app").mkdir()
    (hub / "src_app" / "x.py").write_text("1", encoding="utf-8")
    monkeypatch.setattr(ch, "MAX_EXACT_COUNT_BYTES", 4)
    monkeypatch.setattr(hv, "verify_handoff_envelope_live", lambda **_k: {"passed": True, "status": "OK"})
    def _zero_f(*_a: Any) -> float:
        return 0.0
    def _true_ok(**_k: Any) -> Dict[str, Any]:
        return {"passed": True}
    def _empty_d(**_k: Any) -> Dict[str, Any]:
        return {}
    fp_stub = SimpleNamespace(
        workspace_root=hub, repo_root=hub, project_root=hub, hub_root=hub, explicit_prompt=None,
        _check_root_hygiene=_true_ok, _has_actionable_wal_entries=lambda: False,
        _verify_baseline=_true_ok, _verify_context_sentry=lambda **_k: {"warning": "warn_w"},
        _verify_meta_prompt_gate_state=_empty_d, _get_staging_mtime=_zero_f,
        _resolve_bound_transcript_path=lambda: None, _cache_mem_key="k", _MEMORY_CACHE={},
        _save_state=lambda _r: None, _last_detected_user_prompt="p", _last_root_mtime=0.0,
        _get_root_mtime=lambda: 1.0, conversation_id="c",
    )
    fp_rep = bs._try_fast_pass_report(fp_stub, {"checks": {}, "issues": []}, {"last_transcript_size": 0}, False, True, None, time.perf_counter())
    assert (fc._scan_forbidden_root_dirs(hub, ("src_app",)), bs.NKSessionBootstrap(workspace_root=tmp_path).workspace_root == hub.resolve(), bs.NKSessionBootstrap._resolve_hub_root_for_ws(tmp_path / "a" / "b", tmp_path) == hub.resolve()) == (["src_app"], True, True)
    assert (bs.NKSessionBootstrap._has_compaction_candidate_bytes(b'{"compacted":true}'), ch.count_lines_binary_64kb(old_tp, old_tp.stat().st_size) >= 1, "warn_w" in fp_rep["issues"]) == (True, True, True)
    ((isolated_nk_env / "nk_hooks_env") / "probe_c1.jsonl").write_text("{}", encoding="utf-8")
    ((isolated_nk_env / "nk_hooks_env") / "probe_c2.jsonl").write_text("{}", encoding="utf-8")
    assert bs.NKSessionBootstrap._infer_active_conversation_id(60.0) == ""
    with monkeypatch.context() as mp:
        mp.setattr(wh.sys, "platform", "win32")
        k32_seq = iter([None])
        mp.setattr(wh._consts, "_get_win32_k32", lambda: next(k32_seq, object()))
        assert wh.try_acquire_2pc_mutex_nonblocking(hub) == -1
        exp_hub = wh._consts._get_facade_attr("HUB_ROOT", wh._consts.HUB_ROOT)
        exp_hub_mx = wh._consts.get_canonical_repo_batch_mutex_name(exp_hub)
        mp.setattr(wh._nk_mutex, "try_acquire_mutex_nonblocking", lambda name, k32=None: 7 if name == exp_hub_mx else 9)
        rel_seen: List[int] = []
        mp.setattr(wh._nk_mutex, "release_win32_mutex", lambda h, k32=None: rel_seen.append(h))
        assert (wh.try_acquire_2pc_mutex_nonblocking(None), wh.try_acquire_2pc_mutex_nonblocking(hub)) == (7, 9)
        wh.release_2pc_mutex(7)
        wh.release_2pc_mutex(9)
        wh.release_2pc_mutex(0)
        wh.release_2pc_mutex(1)
        assert rel_seen == [7, 9, 1]


def test_c031_bootstrap_bad_cache_non_finite_root_mtime(
    bootstrap_mod_ws: Path, isolated_nk_env: Path
) -> None:
    """[C-031] Verifica invalidazione fast-cache su root_mtime NaN, +inf e -inf."""
    _ = isolated_nk_env
    mod = load_nk_script_module("nk_session_bootstrap")
    boot_imm = mod.NKSessionBootstrap(workspace_root=bootstrap_mod_ws)
    ws_key, now = str(bootstrap_mod_ws), time.time()
    for bad_val in (float("nan"), float("inf"), float("-inf")):
        payload = {"workspace_root": ws_key, "timestamp_epoch": now, "root_mtime": bad_val}
        boot_imm.fast_cache_file.write_text(json.dumps(payload), encoding="utf-8")
        boot_imm._MEMORY_CACHE.pop(boot_imm._cache_mem_key, None)
        assert fc.is_cache_entry_valid(boot_imm, payload, ws_key, now=now) is False
        assert boot_imm._load_fast_cache() is None
    rep_env = pf.probe_environment()
    exp_64 = sys.maxsize > (2**32)
    assert (bool(rep_env["os"]["platform"]), rep_env["cpu"]["processor"] == rep_env["cpu"]["machine"], rep_env["python"]["is_64bit"], rep_env["cpu"]["architecture"]) == (True, True, exp_64, ("32bit", "64bit")[exp_64])
    assert (rep_env["os"]["is_windows"], rep_env["os"]["is_linux"], rep_env["os"]["is_darwin"]) == (sys.platform == "win32", sys.platform.startswith("linux"), sys.platform == "darwin")
    assert (rep_env["summary"]["total_probed"], rep_env["summary"]["missing_count"]) == (len(rep_env["standard_modules"]) + len(rep_env["third_party_modules"]), rep_env["summary"]["total_probed"] - rep_env["summary"]["available_count"])


def test_c031_root_hygiene_cleanup_and_verify_baseline(
    root_hygiene_ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][C-036][C-037] Copre cleanup root temp, staging dirty/cache, scandir fallback e verify_baseline."""
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=root_hygiene_ws)
    assert (fc.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0), (root_hygiene_ws / "keep.txt").is_file()) == (0, True)
    (root_hygiene_ws / ".wal" / "active.wal").unlink()
    assert (fc.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0), fc.get_staging_mtime(boot) > 0.0, fc.is_staging_dirty(boot), fc._dir_has_non_gitkeep_files(root_hygiene_ws / ".staging")) == (2, True, False, False)

    (root_hygiene_ws / ".staging" / "sub_empty").mkdir(parents=True)
    (root_hygiene_ws / ".staging" / "sub_empty" / ".gitkeep").write_text("", encoding="utf-8")
    (root_hygiene_ws / ".staging" / "real.py").write_text("y = 2\n", encoding="utf-8")
    mt = os.stat(root_hygiene_ws / ".staging").st_mtime
    boot_c = SimpleNamespace(workspace_root=root_hygiene_ws, _cached_staging_mtime=None, _get_staging_mtime=lambda: mt)
    boot_nomx = SimpleNamespace(workspace_root=root_hygiene_ws, _try_acquire_2pc_mutex_nonblocking=lambda _r: None)
    assert (fc.is_staging_dirty(boot), fc.get_root_mtime(boot) > 0.0, fc.is_staging_dirty(boot_c, cached={"staging_mtime": mt, "staging_dirty_warning": True}), fc.cleanup_orphan_root_temp_files(boot_nomx, ttl_seconds=60.0)) == (True, True, True, 0)

    (root_hygiene_ws / "bad.tmp").write_text("1", encoding="utf-8")
    (root_hygiene_ws / "user.py").write_text("1", encoding="utf-8")
    for obj, is_hub, exp in ((boot, False, True), (boot, True, True), (SimpleNamespace(workspace_root=root_hygiene_ws / "missing"), False, False)):
        assert fc.has_root_file_pollution_quick(obj, is_hub_root=is_hub) is exp

    self_ext = SimpleNamespace(workspace_root=root_hygiene_ws, _get_root_mtime=lambda: 10.0, _get_staging_mtime=lambda: 5.0, _is_staging_dirty=lambda cached=None: False, _has_root_file_pollution_quick=lambda is_h: True, _load_fast_cache=lambda: None)
    monkeypatch.setattr(fc, "os", SimpleNamespace(scandir=lambda _p: (_ for _ in ()).throw(OSError("denied"))))
    assert fc.check_root_hygiene(self_ext, use_fast_cache=False)["violations"] == ["bad.tmp", "user.py"]

    bl_ws = tmp_path / "bl_ws"
    bl_ws.mkdir()
    bl_boot = SimpleNamespace(workspace_root=bl_ws, _cached_baseline_stat=None)
    assert sg.verify_baseline(bl_boot)["passed"] is False
    bl = bl_ws / "nk_tracking" / "quality_baseline.json"
    bl.parent.mkdir(parents=True)
    bl.write_text(json.dumps({"pass_rate_pct": 100.0, "total_tests": 12}), encoding="utf-8")
    assert sg.verify_baseline(bl_boot)["total_tests"] == 12
    st = os.stat(bl)
    assert sg.verify_baseline(bl_boot, cached={"baseline_stat": [str(bl), st.st_mtime_ns, st.st_size], "checks": {"quality_baseline": {"passed": True, "cached_hit": 1}}})["cached_hit"] == 1


def test_c031_wal_states_targets_and_quarantine(
    bootstrap_mod_ws: Path, wal_states_ws: SimpleNamespace, tmp_path: Path
) -> None:
    """[C-031][C-037] Copre inspect_wal_state, is_committed_wal, _wal_targets_workspace e quarantine."""
    wh.release_2pc_mutex(None)
    wh.release_2pc_mutex(0)
    mod = load_nk_script_module("nk_session_bootstrap")
    assert wh.has_actionable_wal_entries(mod.NKSessionBootstrap(workspace_root=bootstrap_mod_ws)) is False
    boot = mod.NKSessionBootstrap(workspace_root=wal_states_ws.ws)
    for attr, exp_state in _WAL_CORRUPT_CASES:
        assert wh.inspect_wal_state(getattr(wal_states_ws, attr)) == exp_state
    for attr, exp_state in _WAL_JSONL_CASES:
        assert wh.inspect_wal_state(getattr(wal_states_ws, attr)) == exp_state
    assert wh.has_actionable_wal_entries(boot) is True

    ws_res = wal_states_ws.ws.resolve()
    for attr, exp_hit in _WAL_TARGET_CASES:
        assert wh._wal_targets_workspace(getattr(wal_states_ws, attr), ws_res) is exp_hit
    q1 = wh.quarantine_corrupted_wal(boot, wal_states_ws.bad1)
    assert (q1 is not None, q1.name != "dup.wal", q1.is_file(), wh.quarantine_corrupted_wal(boot, wal_states_ws.wal_dir / "missing_dup.wal")) == (True, True, True, None)
    assert (wh.is_committed_wal(wal_states_ws.empty_c), wh.is_committed_wal(wal_states_ws.bad_c), wh._dir_has_wal_entries(tmp_path / "no_dir"), wh.safe_remove_file(tmp_path / "absent.txt")) == (False, False, False, True)
    assert wh._quarantine_or_remove_wal(wal_states_ws.rm_f, wal_states_ws.q_file, True, 1, 0) == (True, False)


def test_c031_c037_wal_purge_anchor_and_preflight_cli(wal_purge_ws: SimpleNamespace, tmp_path: Path) -> None:
    """[C-031][C-037][C-038] Copre purge_stale_wal_files, check_ssot_anchor, periodic gc e preflight CLI."""
    mod = load_nk_script_module("nk_session_bootstrap")
    pf_ws = wal_purge_ws.pf_ws
    chk = pf.PreflightHealthChecker(workspace_root=pf_ws)
    assert wh.check_ssot_anchor(chk, auto_fix=False)["passed"] is False
    chk.anchor_file.parent.mkdir(parents=True, exist_ok=True)
    chk.anchor_file.write_text('{"event":"A"}\n\n{"event":"A"}\n{bad\n', encoding="utf-8")
    (pf_ws / "session_anchor.jsonl").write_text('{"event":"ROGUE"}\n', encoding="utf-8")
    assert (wh.check_ssot_anchor(chk, auto_fix=True)["passed"], not (pf_ws / "session_anchor.jsonl").exists()) == (True, True)
    (pf_ws / "nk_tracking" / "handoff" / "stashes" / "old.patch").write_text("diff\n", encoding="utf-8")
    assert (pf.check_staging_and_temp(chk, auto_fix=False)["passed"], pf.check_staging_and_temp(chk, auto_fix=True)["passed"]) == (False, True)

    boot_p = mod.NKSessionBootstrap(workspace_root=pf_ws)
    assert wh.purge_stale_wal_files(boot_p, ttl_seconds=60.0)["stale_wals_purged"] == 2
    (pf_ws / ".wal" / "p.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    boot_p._try_acquire_2pc_mutex_nonblocking = lambda _r=None: None
    assert wh.purge_stale_wal_files(boot_p, ttl_seconds=60.0)["mutex_busy"] is True
    boot_p._try_acquire_2pc_mutex_nonblocking = lambda _r=None: -2
    assert wh.purge_stale_wal_files(boot_p, ttl_seconds=60.0)["mutex_error"] is True

    wf, qdir = pf_ws / "tx1.wal", pf_ws / ".wal" / "quarantine"
    wf.write_text('{"state": "PREPARED"}', encoding="utf-8")
    os.utime(wf, (1000.0, 1000.0))
    (qdir / f"{wf.name}.42_0.quarantine").write_text("x", encoding="utf-8")
    chk_s = SimpleNamespace(_is_committed_wal=lambda _p: False, anchor_file=tmp_path / "no_anc.jsonl")
    assert (wh.is_wal_filename("a.wal_2pc.jsonl"), wh._is_stale_uncommitted_wal(chk_s, wf, qdir, 1020.0, 10.0), wh._quarantine_or_remove_wal(wf, qdir, True, 42, 0)) == (True, True, (True, True))

    with pytest.raises(OSError):
        wh._write_anchor_atomic(wal_purge_ws.fparent / "a.jsonl", "{}", tmp_path)
    with pytest.raises(OSError):
        pf._export_probe_report(str(wal_purge_ws.fparent / "p.json"), {}, False)
    assert (pf.maybe_run_periodic_temp_gc(tmp_path, wal_purge_ws.stamp_d, interval_sec=9999.0), wh._ensure_wal_quarantine(tmp_path, tmp_path / "q", False)) == (None, False)


def test_c031_c039_bootstrap_cli_subcommands_probe_and_human(
    tmp_path: Path, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][C-038][C-039][W2a][W2d3] Copre --probe-env, --check-module, subcommands CLI, human report e degraded."""
    mod = load_nk_script_module("nk_session_bootstrap")
    out_json = tmp_path / "probe.json"
    for cli_args, exp_rc, key in (
        (["--probe-env", "--json", "--export", str(out_json)], 0, "summary"),
        (["--check-module", "json", "--json"], 0, "available"),
        (["--check-module", "missing_mod_g3_xyz", "--json"], 1, "available"),
    ):
        rc_c, out_c, _ = call_script_main_captured(mod, cli_args)
        assert rc_c == exp_rc
        assert key in json.loads(out_c)
    assert out_json.is_file() is True

    parser = mod._build_bootstrap_parser()
    base_kw = {"probe_env": False, "check_module": None, "export": None, "json": True, "strict": False, "scaffold_external": False, "name": None, "target": None, "retrofit": False, "dry_run": True, "force": False, "preflight": None}
    a_none, a_chk = SimpleNamespace(**base_kw), SimpleNamespace(**{**base_kw, "check_module": "json"})
    a_sc = SimpleNamespace(**{**base_kw, "scaffold_external": True, "name": "DemoCli", "target": str(tmp_path / "DemoCli")})
    for res_m, exp_m in (
        (mod._maybe_run_probe_env(a_none), None),
        (mod._maybe_run_probe_env(a_chk), 0),
        (mod._maybe_run_scaffold_external(a_none, parser), None),
        (mod._maybe_run_scaffold_external(a_sc, parser), 0),
        (mod._maybe_run_subcommands(a_chk, parser), 0),
    ):
        assert res_m == exp_m

    ws = _setup_ws_base(tmp_path, with_anchor=True)
    capsys.readouterr()
    mod._print_bootstrap_human_report({"status": "PASS", "onboarding_bypass": "ONBOARDING_BYPASS_VERIFIED"})
    h_pass = capsys.readouterr().out
    mod._print_bootstrap_human_report({"status": "FAIL"})
    h_fail = capsys.readouterr().out
    rc_pf, _, _ = call_script_main_captured(mod, ["--root", str(ws), "--preflight", "check", "--json"])
    rc_j, out_j, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--json"])
    rc_h, out_h, _ = call_script_main_captured(mod, ["--root", str(ws), "--force-full"])
    assert ("ONBOARDING: BYPASSED" in h_pass, "ONBOARDING: GATE_ACTIVE" in h_fail, rc_pf, rc_j) == (True, True, 0, 0)
    assert (json.loads(out_j)["status"], rc_h, "PASS" in out_h) == ("PASS", 0, True)

    orig_check = pf.check_module_availability
    avail_map = {"json": True, "pathlib": True, "pydantic": False}
    monkeypatch.setattr(pf, "check_module_availability", lambda m: {"module": m, "available": avail_map[m], "version": "1", "location": "x", "error": None} if m in avail_map else orig_check(m))
    rep_deg = pf.probe_environment()
    assert rep_deg["summary"]["status"] == "DEGRADED"
    assert (pf.run_probe_env_cli(as_json=True, strict=False), pf.run_probe_env_cli(as_json=True, strict=True)) == (0, 1)


def test_c031_c032_bootstrap_constants_compaction_and_profiles(tmp_path: Path) -> None:
    """[C-031][C-032][C-038][W2c1] Copre constants, binary line count, compaction, profile limits e fast-pass helpers."""
    mod = load_nk_script_module("nk_session_bootstrap")
    sub_b = json.dumps({"step_index": 0, "content": "<Agent System Instructions><subagent_reminder>"}).encode("utf-8") + b"\n"
    usr_b = json.dumps({"source": "USER", "content": "ciao"}).encode("utf-8") + b"\n"
    sys_raw = b'"source": "SYSTEM" [Message] sender=abc <env_capsule>'
    assert (mod._valid_token_int(True), mod._extract_record_context_tokens({"input_tokens": 500})[0]) == (None, 500)
    for raw_b, exp_sub in ((b"", False), (sub_b, True), (usr_b, False), (sys_raw, True)):
        assert ch.is_subagent_transcript_head(raw_b) is exp_sub
    for stp, est, prof, act, exp_st in _TRAFFIC_LIGHT_CASES:
        assert ch._compute_fast_traffic_light(stp, est, profile=prof, actual_context_tokens=act)["status"] == exp_st
    for raw_c, exp_c in _COMPACTION_LINE_CASES:
        assert ch.is_compaction_line_bytes(raw_c) is exp_c

    tp, f_empty, big_tp = tmp_path / "lines.jsonl", tmp_path / "e.bin", tmp_path / "big.jsonl"
    tp.write_bytes(b"a\nb\nc\n")
    f_empty.write_bytes(b"")
    big_tp.write_bytes((b'{"type":"USER_INPUT","content":"' + (b"a" * 80) + b'"}\n') * 800)
    assert (ch.count_lines_binary_64kb(tp, tp.stat().st_size), ch.count_post_compaction_binary(big_tp, big_tp.stat().st_size)[0] >= 800) == (3, True)
    for hk_name, exp_cid in _HOOK_CID_CASES:
        assert ch._extract_cid_from_hook_name(hk_name) == exp_cid

    saved: List[Dict[str, Any]] = []
    stub = SimpleNamespace(repo_root=tmp_path, workspace_root=tmp_path, project_root=tmp_path, hub_root=tmp_path, explicit_prompt=None, conversation_id="", _get_staging_mtime=lambda: 1.5, _resolve_bound_transcript_path=lambda: None, _last_detected_user_prompt="p", _last_root_mtime=0.0, _get_root_mtime=lambda: 9.0, _MEMORY_CACHE={}, _save_state=lambda rep: saved.append(rep))
    k_glob = bs._build_cache_mem_key(stub)
    stub.conversation_id = "cid_9"
    k_cid = bs._build_cache_mem_key(stub)
    stub._cache_mem_key, stub._MEMORY_CACHE[k_cid] = k_cid, {"duration_ms": 0.0, "execution_time_ms": 0.0}
    rep_fail = {"status": "PASS", "checks": {}, "issues": [], "duration_ms": 2.0, "execution_time_ms": 2.0}
    bs._finalize_bootstrap_duration(rep_fail, time.perf_counter() - 0.05)
    bs._record_fast_pass_state(stub, rep_fail, {"last_transcript_size": 5, "last_step_count": 2, "latest_user_prompt": "p"}, {"stale_wals_purged": 1}, {"transcript_size": 5, "step_count": 2})
    bs._record_fast_pass_state(stub, rep_fail, {"last_transcript_size": 5, "last_step_count": 2, "latest_user_prompt": "p"}, {"stale_wals_purged": 0, "corrupted_wals_quarantined": 0}, {"transcript_size": 5, "step_count": 2})
    assert ("::global::1.500000" in k_glob, "::cid_9::1.500000" in k_cid, len(saved)) == (True, True, 1)
    assert (ch._coerce_safe_int(-1, nonneg=True, default=-9), ch._resolve_fast_profile_limits("generation")[0], ch._resolve_fast_profile_limits("flash")[:2]) == (-9, 150, (70, 100))


def test_c031_c038_resilience_tail_tokens_and_burst(
    bootstrap_mod_ws: Path, tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-038][W2][W2c1] Copre resilience_tail token parsing, semaforo dinamico, warm fast-pass e burst."""
    mod = load_nk_script_module("nk_session_bootstrap")
    for payload, exp_pair in _CACHE_PAIR_CASES:
        assert rt._extract_in_cache_pair(payload) == exp_pair
    for rec, exp_ctx in _REC_CTX_CASES:
        assert rt._extract_record_context_tokens(rec) == exp_ctx

    st_usr = rt._analyze_step_record_resilience({"type": "USER_INPUT", "created_at": "2026-01-01T00:00:00Z"})
    st_mod = rt._analyze_step_record_resilience({"type": "MODEL_RESPONSE", "usageMetadata": {"promptTokenCount": 60000, "cachedContentTokenCount": 0}, "tool_calls": [{"name": "write_file"}]})
    burst_info = rt._analyze_step_record_resilience({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "write_file"}, {"toolName": "write_to_file"}, {"tool_name": "'write_file'"}]})
    assert (st_usr["is_user"], st_mod["cold_miss"], burst_info["burst"]) == (True, True, True)

    red_msg = rt._build_context_warning("RED", 42, 1000, {"effective_context_tokens": 485_000}) or ""
    assert (ch._compute_fast_traffic_light(10, 1000, profile="generation", actual_context_tokens=260_000)["status"], ch._compute_fast_traffic_light(10, 1000, profile="generation", actual_context_tokens=490_000)["status"], ch._compute_fast_traffic_light(10, 1000, profile="flash", actual_context_tokens=95_000)["status"], "485,000 tokens" in red_msg) == ("WARN", "RED", "WARN", True)

    tp = tmp_path / "warm_tr.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "verifica contesto"}) + "\n" + json.dumps({"source": "MODEL", "usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}) + "\n", encoding="utf-8")
    res1 = mod.NKSessionBootstrap(workspace_root=bootstrap_mod_ws, conversation_id="cid_warm_1", transcript_path=tp).run_bootstrap(fast_stat=True)
    b2 = mod.NKSessionBootstrap(workspace_root=bootstrap_mod_ws, conversation_id="cid_warm_1", transcript_path=tp)
    res2 = b2.run_bootstrap(fast_stat=True)
    assert (res1["checks"]["context_sentry"]["actual_context_tokens"], b2._can_fast_pass(), res2["checks"]["fast_stat"]["status"]) == (42_000, True, "PASS")

    tr_risk = tmp_path / "tail_risk.jsonl"
    prefix = b'{"type":"USER_INPUT","content":"ok"}\n' + (b" \n" * 8200) + b'{"type":"USER_INPUT","content":"safe"}\n'
    tr_risk.write_bytes(prefix + b'{"type":"MODEL_RESPONSE","input_tokens":1200,"tool_calls":[{"name":"write_file"},{"name":"write_file"},{"name":"write_file"}]}\n')
    assert (rt._inspect_tail_resilience_risks(tr_risk)["rpc_stream_burst_risk"], rt._inspect_tail_resilience_risks(tr_risk, t_size=len(prefix))["rpc_stream_burst_risk"]) == (True, False)


def test_c031_c038_resilience_tail_estimates_and_transcript_scan(
    tail_scan_ws: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][C-038] Copre fast_tail_estimate, _estimate_steps_and_tokens e resolve_bound_transcript_path."""
    boot_stub = SimpleNamespace(model_profile="generation", _has_compaction_candidate_bytes=lambda c: b"COMPACT" in c, _count_post_compaction_binary=lambda _p, sz: (3, max(4, sz)))
    sentry_stub = SimpleNamespace(get_traffic_light_status=lambda step_count, est_tokens, profile="", actual_context_tokens=None: {"status": "GREEN", "step_count": step_count, "estimated_tokens": est_tokens})
    r_nocache = rt.fast_tail_estimate(boot_stub, tail_scan_ws.tf, tail_scan_ws.sz1, None, sentry=None)
    cached = {"last_transcript_size": tail_scan_ws.sz1, "last_step_count": 1, "last_transcript_path": str(tail_scan_ws.tf), "checks": {"context_sentry": {"estimated_tokens": 5}}}
    r_same = rt.fast_tail_estimate(boot_stub, tail_scan_ws.tf, tail_scan_ws.sz1, cached, sentry=sentry_stub)
    tail_scan_ws.tf.write_bytes(b'{"type":"USER_INPUT"}\n{"type":"AGENT"}\n')
    r_delta = rt.fast_tail_estimate(boot_stub, tail_scan_ws.tf, tail_scan_ws.tf.stat().st_size, cached, sentry=sentry_stub)
    tail_scan_ws.tf.write_bytes(b'{"type":"USER_INPUT"}\n{"COMPACT":true}\n')
    r_cmp = rt.fast_tail_estimate(boot_stub, tail_scan_ws.tf, tail_scan_ws.tf.stat().st_size, cached, sentry=None)
    assert (r_nocache["step_count"], r_same["profile"], r_delta["step_count"] > 1, r_cmp["step_count"]) == (3, "generation", True, 3)

    stub = SimpleNamespace(
        _has_compaction_candidate_bytes=lambda _b: False, _count_post_compaction_binary=lambda _p, sz: (99, sz),
        transcript_path=None, explicit_transcript_path=None, conversation_id="cid_td",
        _extract_user_prompt_from_line=ch.extract_user_prompt_from_line,
    )
    c_base = {"last_transcript_path": str(tail_scan_ws.tr), "last_transcript_size": tail_scan_ws.sz_d, "last_step_count": 4, "checks": {"context_sentry": {"estimated_tokens": 20}}}
    s_hit, t_hit = rt._estimate_steps_and_tokens(stub, tail_scan_ws.tr, tail_scan_ws.tr.stat().st_size, c_base)
    s_same, t_same = rt._estimate_steps_and_tokens(stub, tail_scan_ws.tr, tail_scan_ws.sz_d, c_base)
    s_miss, _ = rt._estimate_steps_and_tokens(stub, tail_scan_ws.tr, tail_scan_ws.sz_d + 100_000, c_base)
    assert (s_hit, t_hit > 20, s_same, t_same, s_miss) == (5, True, 4, 20, 99)

    monkeypatch.setenv("USERPROFILE", str(tail_scan_ws.home))
    assert ch.resolve_bound_transcript_path(stub) == tail_scan_ws.cid_tr
    stub.conversation_id = "default_0"
    assert ch.resolve_bound_transcript_path(stub) is None
    with open(tail_scan_ws.cid_tr, "rb") as bf:
        assert ch._scan_open_transcript_tail(stub, bf, tail_scan_ws.cid_tr.stat().st_size, 16) == "ultimo prompt"
    with open(tail_scan_ws.empty_tr, "rb") as bf_e:
        assert ch._scan_open_transcript_tail(stub, bf_e, 0, 16) is None
    stub_rt = SimpleNamespace(explicit_transcript_path=None, conversation_id="cid_r", _find_recent_transcript=lambda _b: None)
    assert rt._resolve_active_transcript_file(stub_rt, True, {"conversation_id": "cid_r", "last_transcript_path": str(tail_scan_ws.rec_tr)}) == tail_scan_ws.rec_tr
    assert rt.find_recent_transcript(stub_rt, tmp_path / "no_brain") is None


def test_c031_handoff_verify_io_guards_and_transcript(
    handoff_io_ws: SimpleNamespace, tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][W2d2][W2d3] Copre guardie IO handoff_verify, _read_handoff_input, _read_transcript_handoff e overlay."""
    allowed = (handoff_io_ws.hub.resolve(), handoff_io_ws.proj.resolve(), handoff_io_ws.ext_root.resolve())
    assert (hv._sanitize_cid("auto"), hv._is_valid_cid("cid-valid_1.0")) == ("", True)
    for bad_cid in ("../bad", "", "..", "default_abc"):
        assert hv._is_valid_cid(bad_cid) is False
    assert (hv._is_repo_root_in_scope(handoff_io_ws.ext_app, allowed), hv._is_repo_root_in_scope(handoff_io_ws.online, allowed), hv._resolve_scope_candidate(tmp_path / "NK Proget" / "Online" / "Demo")) == (True, False, None)

    handoff_io_ws.anc.write_text('{"conversation_id": "other"}\n', encoding="utf-8")
    tail_other = hv._inspect_anchor_tail(handoff_io_ws.proj, "cid_1")
    handoff_io_ws.anc.write_text("{corrupt\n", encoding="utf-8")
    tail_corr = hv._inspect_anchor_tail(handoff_io_ws.proj, "cid_1")
    s1, m1 = hv._resolve_live_state_sha256(handoff_io_ws.proj, lambda _p: "a" * 64)
    _, m2 = hv._resolve_live_state_sha256(handoff_io_ws.proj, lambda _p: "a" * 64)
    assert (tail_other, tail_corr, hv._read_anchor_tail_cid(handoff_io_ws.sess_anc)) == (("other", False), (None, True), (None, True))
    assert (s1 == "a" * 64, m1, m2) == (True, "COLD_DEEP_HASH", "FAST_STAT_HIT")

    handoff_io_ws.fb.write_text("fallback prompt", encoding="utf-8")
    for pt, hf_a, tp_a, exp in (
        ("  hi ", None, None, ("  hi ", "prompt_text")),
        (None, handoff_io_ws.hf, None, ("envelope", "handoff_file")),
        (None, None, handoff_io_ws.tp, ("[NK-ANCHOR:ok]", "transcript")),
        (None, None, None, ("fallback prompt", "next_session_prompt")),
    ):
        assert hv._read_handoff_input(tmp_path, pt, hf_a, tp_a) == exp
    for attr, has_fb, exp_r in (("tr_ws", False, None), ("tr_pl", True, None), ("tr_pl", False, "plain hello"), ("tr_pa", True, "PASSIVE_SESSION_STATE_HANDOFF ok"), ("tp", True, "[NK-ANCHOR:ok]")):
        assert hv._read_transcript_handoff(getattr(handoff_io_ws, attr), has_fb=has_fb) == exp_r

    ov_calls: List[Tuple[Any, ...]] = []
    monkeypatch.setattr(nkc, "_prepend_pkg_overlay", lambda *a: ov_calls.append(a))
    hv._ensure_handoff_staging_overlay()
    monkeypatch.setattr(hv, "__file__", str(tmp_path / ".staging" / "scripts" / "_internal" / "nk_session_bootstrap" / "handoff_verify.py"))
    hv._ensure_handoff_staging_overlay()
    assert len(ov_calls) == 1


def test_c031_c036_handoff_verify_v2_pool_drifts_and_t12(tmp_path: Path) -> None:
    """[C-031][C-036] Copre _verify_single_repo, drift flags, legacy T12, _run_repo_pool, firewall e live V2."""
    hub, proj = tmp_path / "NK_Hub", tmp_path / "Proj"
    (proj / "nk_tracking" / "anchor").mkdir(parents=True)
    (proj / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"conversation_id":"other"}\n', encoding="utf-8")
    hub.mkdir()
    roots = hv._build_allowed_repo_roots(hub, proj)
    def _no_anc(*_a: Any, **_k: Any) -> Tuple[List[str], bool, List[str], str]:
        return ([], False, [], "")
    def _pn_head(_p: Any) -> Dict[str, Any]:
        return {"patch_notes_head": {"patch_notes_sha256": "p" * 64}}
    def _sha_s(_p: Any) -> str:
        return "s" * 64
    deps = (_no_anc, _pn_head, _sha_s)
    for rid, rpath, state, allow, field, exp_v in (
        ("out", tmp_path / "outside", {}, [hub], "cache_mode", "OUT_OF_SCOPE"),
        ("miss", tmp_path / "no_repo", {}, None, "drifts", ["REPO_MISSING", "SHA256_MISMATCH"]),
        ("ok", proj, {"state_sha256": "s" * 64, "patch_notes_head": {"patch_notes_sha256": "p" * 64}}, roots, "status", "OK"),
        ("bad", proj, {"state_sha256": "0" * 64}, roots, "status", "DRIFT"),
    ):
        assert hv._verify_single_repo(rid, rpath, state, "c1", ("out",), 0, deps, allowed_roots=allow)[1][field] == exp_v

    drifts_pn, drifts_cid, drifts_sc = [], [], []
    hv._check_patch_notes_drift(proj, {"patch_notes_sha256": "x" * 64}, lambda _p: {"patch_notes_sha256": "y" * 64}, drifts_pn)
    hv._check_anchor_cid_drift(proj, {"tracking_last_conversation_id": "cid1"}, "cid1", (), drifts_cid)
    dirty, cnt, cids = hv._check_staging_and_conc_drifts(proj, {"staging_dirty": False}, "c1", (), 0, lambda *_a, **_k: (["x.py"], True, ["cid_other"], "CORRUPT_ANCHOR_TAIL"), ("ex1",), drifts_sc)
    assert (hv._has_staging_drift(["x.py"], {"staging_dirty": False}), drifts_pn, bool(drifts_cid)) == (True, ["SHA256_MISMATCH"], True)
    assert (dirty, cnt, cids, drifts_sc) == (True, 1, ["cid_other"], ["STAGING_DRIFT", "CONCURRENT_SESSION_WRITE", "ANCHOR_CORRUPTED"])

    fw_map = {False: _EMPTY_FW, True: _FAIL_FW}
    passive_txt = f"{efw.T12_HEADER_PREFIX}\nModalita: PASSIVE\n{efw.T12_START}\n### 1. Stato\n```json\n{{\"ok\": true}}\n```\n{'b' * 64}\n{efw.T12_END}"
    for txt, src, ok_t12, bad_fw, exp_r in _LEGACY_T12_CASES:
        assert hv._verify_legacy_t12(0.0, txt, src, lambda _c, _ok=ok_t12: (_ok, "OK" if _ok else "BAD_T12"), fw_map[bad_fw])["reason"] == exp_r
    assert hv._verify_legacy_t12(0.0, passive_txt, "prompt", lambda _c: (True, "OK"), _EMPTY_FW)["handoff_format"] == "LEGACY_T12"

    pool_res = hv._run_repo_pool([(rid, tmp_path, {}) for rid in ("Hub", "Hub")], "c1", (), 0, (_no_anc, lambda _p: {"patch_notes_sha256": ""}, lambda _p: "a" * 64), (), [tmp_path])
    body = {"schema_version": "2.0.0", "handoff_id": "hv_e2e", "conversation_id": "cid_sender", "state_sha256": "0" * 64, "external_live_calls_prohibited": True, "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "payload": {"handoff_mode": "PASSIVE_STANDBY", "ecosystem_repos": [{"id": tmp_path.name, "repo_root": str(tmp_path), "state_sha256": "0" * 64}], "transcript_raw_jsonl_included": False}}
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    wire = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    res_live = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text=wire, receiver_cid="cid_recv")
    assert ("DUPLICATE_REPO_ID" in pool_res["Hub"]["drifts"], hv._summarize_v2_res(0.0, "PASSIVE_STANDBY", {"hub": {"drifts": [], "cache_mode": "FAST_STAT_HIT"}}, "prompt")["passed"]) == (True, True)
    assert (hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", _EMPTY_FW, lambda _m: []), res_live["handoff_format"], res_live["provenance"]) == (None, "HANDOFF_V2", "VERIFIED_V2_SHA256")


def test_c040_preflight_health_retention_bak(
    gc_and_retention_ws: SimpleNamespace, tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-040][W1][W_D3] Copre --preflight check/auto-fix, RO anchor, report retention e bak prune."""
    mod = load_nk_script_module("nk_session_bootstrap")
    rc1, out1, _ = call_script_main_captured(mod, ["--preflight", "check", "--root", str(gc_and_retention_ws.hub), "--check-only", "--json"])
    rc2, out2, _ = call_script_main_captured(mod, ["--preflight", "check", "--root", str(gc_and_retention_ws.hub), "--json"])
    assert (rc1, json.loads(out1)["status"], rc2, json.loads(out2)["status"]) == (1, "FAIL", 0, "HEALTHY_GREEN")

    chk_ret = pf.PreflightHealthChecker(workspace_root=gc_and_retention_ws.ret_ws)
    ro_ret = pf._check_report_retention(chk_ret, auto_fix=False, max_per_target=2)
    fix_ret = pf._check_report_retention(chk_ret, auto_fix=True, max_per_target=2)
    pf._prune_bak_files(chk_ret)
    assert (ro_ret["passed"], fix_ret["passed"], len(list(gc_and_retention_ws.rep.glob("IB-*.md")))) == (False, True, 2)

    ws_ro = tmp_path / "ws_ro"
    (ws_ro / "nk_tracking" / "anchor").mkdir(parents=True)
    (ws_ro / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"ok":1}\n{bad_json\n', encoding="utf-8")
    assert pf.PreflightHealthChecker(workspace_root=ws_ro).run_full_check(auto_fix=False)["checks"]["ssot_anchor"]["passed"] is False
    wv_res = pf.run_preflight_conflicts_or_waves("waves", ws_ro, plans_json=json.dumps([{"task_id": "t1", "declared_write_set": ["a.py"]}]))
    assert wv_res["status"] == "PASS" and wv_res["mode"] == "waves"


def test_c040_gc_stale_temp_artifacts(gc_temp_ws: SimpleNamespace, tmp_path: Path) -> None:
    """[C-040] Copre gc_stale_temp_artifacts, WAL/hooks rimossi, probe env CLI e report files shallow."""
    res_gc = pf.gc_stale_temp_artifacts(gc_temp_ws.ws_gc, max_age_hours=1.0, diag_keep_recent=0, temp_root=gc_temp_ws.gc_tmp, lanes_fn=lambda *_a, **_k: {"inactive_dirty": {}})
    for key, exp_val in _GC_REMOVED_EXPECTED:
        assert res_gc[key] == exp_val
    assert ("stale_bkt" in res_gc["wal_buckets_removed"], "old_hook.tmp" in res_gc["hooks_files_removed"]) == (True, True)
    exp_f = tmp_path / "exp_h.json"
    no_tmp = pf.gc_stale_temp_artifacts(tmp_path, max_age_hours=1.0, temp_root=tmp_path / "no_tmp_root", lanes_fn=lambda *_a, **_k: (_ for _ in ()).throw(OSError("e")))
    assert (no_tmp["diagnostics_removed"], pf.run_probe_env_cli(export_path=str(exp_f), as_json=False), pf._collect_report_files_shallow(tmp_path / "no_rep")) == ([], 0, [])


def test_c084_ssot_governance_baseline_and_bridge_parity(tmp_path: Path) -> None:
    """[C-040][C-084] Copre baseline alignment (esterna/hub/corrotta), expected_skills e root_bridge_parity."""
    ext_ws = tmp_path / "ext_app"
    (ext_ws / "src_app").mkdir(parents=True)
    (ext_ws / "nk_tracking").mkdir(parents=True)
    ext_chk = _make_sg_chk(ext_ws)
    miss_ext = sg.check_baseline_alignment(ext_chk)["passed"]
    bl_ext = ext_ws / "nk_tracking" / "quality_baseline.json"
    bl_ext.write_text(json.dumps({"total_tests": 4, "failed_tests": 0, "pass_rate_pct": 100.0}), encoding="utf-8")
    ok_ext = sg.check_baseline_alignment(ext_chk)["external_app"]
    bl_ext.write_text("{broken", encoding="utf-8")
    assert (miss_ext, ok_ext, sg.check_baseline_alignment(ext_chk)["passed"], sg._pick_metric_num({"a": True}, {"c": 3}, ("a", "c")), sg._pick_metric_num({}, {}, ("x",))) == (False, True, False, 3.0, None)

    for live_b, stage_b, exp_ok in (
        ({"total_tests": 2, "failed_tests": 1, "pass_rate_pct": 50.0}, {}, False),
        ({"metrics": {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}}}, {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}}, True),
        ({"unit_tests_total": 0, "failed_tests": 0, "pass_rate_pct": 100.0}, {}, False),
        ({"unit_tests_total": 1, "failed_tests": 0, "pass_rate_pct": 99.9}, {}, False),
    ):
        assert sg._check_external_app_baseline(live_b, stage_b)["passed"] is exp_ok

    ws_cnt, stg_cnt = tmp_path / "rws", tmp_path / "rws" / ".staging"
    (ws_cnt / "nk_genome").mkdir(parents=True)
    (stg_cnt / "nk_genome").mkdir(parents=True)
    c_miss = sg.get_expected_skills_count(ws_cnt, stage_dir=stg_cnt)
    (ws_cnt / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"summary": {"total_skills": 1}}), encoding="utf-8")
    (stg_cnt / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"summary": {"total_skills": 0}}), encoding="utf-8")
    c_one, c_fall = sg.get_expected_skills_count(ws_cnt), sg.get_expected_skills_count(ws_cnt, stage_dir=stg_cnt)
    (stg_cnt / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"skills_index": {"A": {}, "B": {}}}), encoding="utf-8")
    assert (c_miss, c_one, c_fall, sg.get_expected_skills_count(ws_cnt, stage_dir=stg_cnt)) == (6, 1, 1, 2)

    hub = tmp_path / "NK_Hub"
    (hub / ".staging" / "nk_docs_and_setup").mkdir(parents=True)
    (hub / "src_app").mkdir(parents=True)
    (hub / "nk_tracking").mkdir(parents=True)
    (hub / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"skills_audited": 1, "crv_macro_phases": 2, "unit_tests_pass_pct": 80.0}}), encoding="utf-8")
    rb_p = tmp_path / ".agents" / "AGENTS.md"
    rb_p.parent.mkdir(parents=True)
    rb_p.write_text("bad\n", encoding="utf-8")
    (hub / ".staging" / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text("bridge\n", encoding="utf-8")
    chk_h = _make_sg_chk(hub, stage_dir=hub / ".staging")
    res_p, miss_br = sg._check_root_bridge_parity(chk_h)
    assert (sg.check_baseline_alignment(chk_h)["passed"], res_p == rb_p, "root_bridge_AGENTS.md_sha256_parity" in miss_br) == (False, True, True)
    for rel_p, exp_rel in (("SKILL.md", True), ("plugins/nk-gate/agents/NK-X.md", True), ("rules/AGENTS.md", False)):
        assert sg._is_skill_or_agent_rel(rel_p) is exp_rel


def test_c084_ssot_overlay_tombstones_rules_and_tail_risks(
    overlay_rules_ws: SimpleNamespace, tmp_path: Path
) -> None:
    """[C-084] Copre simboli SSOT, collect_agents_overlay, tombstone errors, rule audit e tail risks."""
    ws, del_f = overlay_rules_ws.ws, overlay_rules_ws.del_f
    chk = _make_sg_chk(ws, stage_dir=ws / ".staging", expected_version=NK_VERSION)
    ov = sg.collect_agents_overlay(chk)
    seen, dups = sg._scan_md_rule_defs("# H\n## [RULE-01] A\n## [RULE-01] B\n")
    orph = sg._scan_overlay_rule_refs({"rules/r.md": ws / ".agents" / "rules" / "r.md", "bin.pyc": ws / ".agents" / "__pycache__" / "x.pyc"}, seen)
    mm = sg._check_skill_agent_versions({"AGENTS.md": ws / ".agents" / "AGENTS.md"}, "no ver") + sg._check_json_versions(chk)
    assert ov.get("skills/keep.md") == ws / ".staging" / ".agents" / "skills" / "keep.md"
    for absent_k in ("skills/del.md", "__pycache__/x.pyc", ".pytest_cache/c.txt"):
        assert absent_k not in ov
    assert (seen, dups, orph, "nk_tracking/quality_baseline.json:MISSING" in mm) == ({"RULE-01"}, ["RULE-01"], {"RULE-77": ["rules/r.md"]}, True)

    del_f.write_text("{corrupt", encoding="utf-8")
    sg.collect_agents_overlay(chk)
    err_corr = chk._last_tombstone_error or ""
    chk._last_tombstone_error = None
    del_f.unlink()
    chk._collect_agents_overlay = lambda: {"AGENTS.md": ws / ".agents" / "AGENTS.md"}
    skip_plain = sg.check_ssot_governance(chk)["skipped"]
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": NK_VERSION}), encoding="utf-8")
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"version": NK_VERSION}), encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text(f"# Versione {NK_VERSION}\n## [RULE-A]\n", encoding="utf-8")
    res_ok = sg.check_ssot_governance(chk)
    assert ("Corrupt .deleted_files.json" in err_corr, skip_plain, res_ok["passed"], res_ok["defined_rules_count"]) == (True, True, True, 1)

    ws_e = tmp_path / "ssot_e"
    (ws_e / "nk_genome").mkdir(parents=True)
    (ws_e / "nk_tracking").mkdir(parents=True)
    (ws_e / ".staging").mkdir()
    (ws_e / "nk_genome" / "nk_registry_manifest.json").write_text("[]", encoding="utf-8")
    (ws_e / "nk_tracking" / "quality_baseline.json").write_text("[1, 2]", encoding="utf-8")
    chk_e = _make_sg_chk(ws_e)
    tomb = ws_e / ".staging" / ".deleted_files.json"
    tomb.write_text('{"bad": 1}', encoding="utf-8")
    del_s = sg._load_tombstone_deleted(chk_e, tomb)
    assert (sg.get_expected_skills_count(ws_e), sg.check_baseline_alignment(chk_e)["passed"], del_s) == (6, False, set())

    empty_tr, big_tr = tmp_path / "e_rt.jsonl", tmp_path / "big_rt.jsonl"
    empty_tr.write_bytes(b"")
    big_tr.write_bytes((b'{"type":"AGENT","text":"' + (b"x" * 120) + b'"}\n') * 700 + b'{"type":"MODEL_RESPONSE","timestamp":"2026-01-01T00:00:00Z","usageMetadata":{"promptTokenCount":500}}\n{"type":"USER_INPUT","timestamp":"2026-01-01T00:01:00Z","content":"hi"}\n' + (b'{"type":"MODEL_RESPONSE","usageMetadata":{"promptTokenCount":500}}\n') * 12)
    assert (rt._inspect_tail_resilience_risks(empty_tr)["effective_context_tokens"], rt._inspect_tail_resilience_risks(big_tr)["effective_context_tokens"]) == (0, 500)


def test_c033_registry_indexer_sync_verify_and_integrity(
    registry_hub_ws: Path, tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033][C-085][W2d2][W3] Copre sync/verify/drift, internal_integrity fail-closed e lazy __getattr__."""
    nsh = load_nk_script_module("nk_session_handoff")
    idx = nsh.NKRegistryIndexer(workspace_root=registry_hub_ws, global_config_dir=tmp_path / "gcfg")
    ver_miss, sync_res, ver_ok, mf_loaded = idx.verify(), idx.sync(), idx.verify(), idx.load_manifest()
    (registry_hub_ws / "scripts" / "sample_tool.py").write_text('"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 2\n', encoding="utf-8")
    ver_drift = idx.verify()
    rc_cli, out_cli, _ = call_script_main_captured(nsh, ["--root", str(registry_hub_ws), "--sync-registry", "--verify-registry", "--json"])
    (registry_hub_ws / "nk_tracking" / "internal_integrity_index.json").unlink()
    ver_noint = idx.verify()
    assert (ver_miss["passed"], sync_res["status"], ver_ok["status"], "sample_tool.py" in (mf_loaded or {}).get("scripts_index", {})) == (False, "SYNCED", "VALID", True)
    assert (ver_drift["status"], rc_cli, json.loads(out_cli)["verify_status"], any("internal_integrity_index.json mancante" in i for i in ver_noint["issues"])) == ("DRIFT_DETECTED", 0, "VALID", True)

    stg, ws_r = tmp_path / "stg_r", tmp_path / "ws_r"
    (stg / "nk_tracking").mkdir(parents=True)
    (ws_r / "scripts" / "schemas").mkdir(parents=True)
    (ws_r / "scripts" / "schemas" / "s.py").write_text("X = 1\n", encoding="utf-8")
    (ws_r / "nk_genome").mkdir(parents=True)
    (ws_r / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"skills_index": {"s1": {}, "s2": {}}, "scripts_index": {"a": {}}}), encoding="utf-8")
    (stg / "nk_tracking" / "internal_integrity_index.json").write_text(json.dumps({"files": {}}), encoding="utf-8")
    idx_r = nsh.NKRegistryIndexer(workspace_root=ws_r, stage_dir=stg, global_config_dir=tmp_path / "gcfg2")
    assert (idx_r._previous_manifest_counts(ws_r / "nk_genome", False, False), len(tax.collect_internal_integrity_index(ws_r, stg, include_tests=False)["files"]), hcli._load_shard_json(ws_r / "nk_genome", "shards/missing.json"), len(idx_r._verify_internal_integrity())) == ((2, 1), 1, None, 1)
    assert (callable(nsh.locate_transcript), "locate_transcript" in dir(nsh)) == (True, True)
    with pytest.raises(AttributeError):
        getattr(nsh, "_nonexistent_handoff_symbol_w2d2")


def test_c031_c033_handoff_transcript_cursor_and_anchors(tmp_path: Path) -> None:
    """[C-031][C-033][W2d2] Copre transcript cursor incrementale, telemetry v2, FSM checkpoint e dispatch anchors."""
    nsh = load_nk_script_module("nk_session_handoff")
    tr = tmp_path / "cur.jsonl"
    pad_u = b'{"type":"USER_INPUT","content":"' + (b"a" * 520) + b'","timestamp":"2026-01-01T00:00:00Z"}\n'
    tr.write_bytes(pad_u)
    s1 = nsh_pkg._scan_transcript_core(str(tr))
    tr.write_bytes(pad_u + b'{"source":"MODEL","input_tokens":100}\n{"type":"USER_INPUT","content":"u2","timestamp":"2026-01-01T00:01:00Z"}')
    s2 = nsh_pkg._scan_transcript_core(str(tr))
    s2_hit = nsh_pkg._scan_transcript_core(str(tr))
    tr.write_bytes(tr.read_bytes() + b'\n{"compacted":true,"summary":"ok","type":"CONTEXT_SUMMARY"}\n')
    s3 = nsh_pkg._scan_transcript_core(str(tr))
    for ts_in, exp_ts in ((True, ""), ("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"), (10**25, "")):
        assert nsh_pkg._format_scalar_ts(ts_in) == exp_ts
    assert (s2[0], s2_hit == s2, s3[4] >= 1, nsh_pkg._read_transcript_summary_fast(str(tr))[0] == 0) == (3, True, True, True)

    emp = tmp_path / "emp_v2.jsonl"
    emp.write_bytes(b"")
    wv_f = tmp_path / "wave.json"
    wv_f.write_text(json.dumps({"wave_index": 1, "tasks": [{"id": "t1"}]}), encoding="utf-8")
    anc_b, anc_c, tv_f = tmp_path / "ab.jsonl", tmp_path / "ac.jsonl", tmp_path / "tv03.jsonl"
    anc_b.write_text("[1]\n", encoding="utf-8")
    anc_c.write_text("{bad\n", encoding="utf-8")
    tv_f.write_text("<SYSTEM_MESSAGE> sender=parent\n", encoding="utf-8")
    assert nsh_pkg.extract_transcript_telemetry_v2(emp)["steps"] == 0
    for fn, args in ((nsh_pkg.record_fsm_checkpoint, (True, "PASS")), (nsh_pkg.record_fsm_checkpoint, ("bad", "PASS")), (nsh_pkg.record_wave_dispatch_anchor, (True, [])), (nsh_pkg.record_wave_dispatch_from_raw, ('"scalar"',)), (nsh_pkg.record_wave_dispatch_from_raw, ("-1",))):
        with pytest.raises(ValueError):
            fn(*args)
    assert (nsh_pkg.record_wave_dispatch_from_raw(str(wv_f), dry_run=True)["task_count"], nsh_pkg.record_wave_dispatch_from_raw('[{"id":"t2"}]', dry_run=True)["task_count"]) == (1, 1)
    assert (nsh_pkg._scan_last_fsm_checkpoint(anc_b), nsh_pkg._scan_last_fsm_checkpoint(anc_c)) == ((None, True), (None, True))
    assert (hc.resolve_session_tracking_dir(tmp_path, "../bad"), bool(hc._resolve_git_executable()), hc._is_subagent_transcript_tv03(str(tmp_path / "miss_tv.jsonl")), hc._is_subagent_transcript_tv03(str(tv_f))) == (None, True, False, True)


def test_c033_handoff_cli_ecosystem_and_engine(handoff_eco_ws: SimpleNamespace, tmp_path: Path) -> None:
    """[C-033] Copre cli_helpers, ecosystem_scanner e handoff_engine edge helpers."""
    nsh = load_nk_script_module("nk_session_handoff")
    rc_cc, _, _ = call_script_main_captured(nsh, ["--root", str(handoff_eco_ws.cc_ws), "--compact-checkpoint", "--conversation-id", "cid_cc", "--json"])
    rc_ser, _, _ = call_script_main_captured(nsh, ["--root", str(handoff_eco_ws.cc_ws), "--serialize", "--dry-run"])
    for fn, args, exp_v in (
        (hcli._read_json_dict_safe, (handoff_eco_ws.bad_lat,), None),
        (hcli._global_json_t12_status, (tmp_path / "no_p", "c1"), None),
        (hcli._read_hard_denies_tail, ("../bad",), []),
    ):
        assert fn(*args) == exp_v
    assert (rc_cc, rc_ser) == (0, 0)

    diffs, _ = eco.build_staging_diffs_for_continuation([{"repo_id": "d", "repo_root": str(handoff_eco_ws.diff_ws), "staging_entries": [{"rel_path": ".staging/f.py", "sha256": "a", "ownership": "OWN_SESSION"}, {"rel_path": ".staging/miss.py", "sha256": "b", "ownership": "OWN_SESSION"}]}])
    assert (len(eco._trim_excerpt_clean("alpha beta gamma delta", 18)) <= 18, eco._resolve_external_project_hub(handoff_eco_ws.loc_app, handoff_eco_ws.hub_n) == handoff_eco_ws.hub_n.resolve(), eco.resolve_hub_and_project_roots(tmp_path)[0] == handoff_eco_ws.hub_n.resolve()) == (True, True, True)
    assert ("PlainDir" in eco.discover_ecosystem_repos_detailed(handoff_eco_ws.hub_n, tmp_path / "other_p", True)[1], eco._classify_staging_ownership("a.py", 10, True, True, set(), 1), len(diffs)) == (True, "EXTERNAL_CONCURRENT", 2)

    assert ([eco._read_fastguard_ts_from_file(p) for p in handoff_eco_ws.fgs], he._read_latest_2pc_promotion_milestone(handoff_eco_ws.he_ws)) == ([0, 0, 1767225600000000000, 0], ("NK-GEN-2.0", 0))
    for st_in, exp_st in _MAP_RSI_CASES:
        assert he._map_rsi_status(st_in, 0, 0, True) == exp_st
    for raw_rec in ("", "{bad", "[]"):
        assert he._parse_rsi_record_dict(raw_rec) is None
    assert (he._record_gates_ok({"g_hard": 0}), he._extract_2pc_promo_candidate('{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"Auto-Saved Milestone"}')) == (False, None)


def test_c033_c085_registry_hygiene_shards_and_rehydrate(shard_manifests: SimpleNamespace) -> None:
    """[C-033][C-084][C-085] Copre scan_global_hygiene_profile, compattazione/reidratazione shard e budget 3150B."""
    mod = load_nk_script_module("nk_session_handoff")
    prof = mod.NKRegistryIndexer(workspace_root=shard_manifests.ws, global_config_dir=shard_manifests.gcfg).scan_global_hygiene_profile(1)
    assert (prof["disabled_external_skills_count"] >= 1, prof["context_pollution_detected"]) == (True, True)

    raw_shard = tax._serialize_domain_shard(
        "DOM-03",
        {"domain_id": "DOM-03", "name": "BUILD", "primary_skill": "SK", "keywords": ["a", "b", "c", "d", "e"]},
        {"SK": {"domain_id": "DOM-03", "native_subagent": "NK-Builder-Agent", "tools": ["read_file"], "sha256": "0" * 64, "description": "x" * 60}},
        {"tool.py": {"domain_id": "DOM-03", "sha256": "1" * 64, "classes": ["A", "B", "C", "D"], "cli_flags": ["--a", "--b", "--c", "--d", "--e", "--f", "--g"]}},
        {"NK-Builder-Agent": {"domain_id": "DOM-03", "tools": ["read_file"], "sha256": "2" * 64, "enable_write_tools": True}},
        {"kw1": ["SK", "mode_c"], "kw2": ["SK", "mode_a"]},
    )
    shard_path = shard_manifests.ws / "nk_genome" / "shards" / "DOM-03.json"
    shard_path.parent.mkdir(parents=True)
    shard_path.write_text(raw_shard, encoding="utf-8")
    rehy = hcli.rehydrate_manifest_from_shards(shard_manifests.ws / "nk_genome" / "nk_registry_manifest.json", {"version": "1.0.0-Generation", "shards": {"DOM-03": "shards/DOM-03.json"}, "domains": {}})
    assert ("SK" in rehy["skills_index"], "kw1" in rehy["intent_dispatch_table"], len(raw_shard.encode("utf-8")) <= tax.SHARD_MAX_BYTES) == (True, True, True)

    slim, _ = tax.build_shards_and_slim_manifest(SimpleNamespace(stage_dir=Path(".") / ".staging", workspace_root=Path("."), _load_staging_deleted_paths=lambda: set()), shard_manifests.full_manifest)
    assert (len(tax._compact_json(slim).encode("utf-8")) <= tax.MANIFEST_MAX_BYTES, "intent_dispatch_table" in slim) == (True, True)
    with pytest.raises(ValueError, match="3150"):
        tax._shrink_slim_manifest(shard_manifests.bad_slim)

    merged: Dict[str, Any] = {}
    hcli._apply_dom00_shard({"global_hygiene_profile": {"ok": True}, "milestone_anchor_id": "M1"}, merged)
    unpacked = hcli._unpack_shard_intents({"_routes": [["SK1", "mode_a", ["kw1", "kw2"]]], "kw3": ["SK2", "mode_b"]})
    flags8 = ["--f0", "--f1", "--f2", "--f3", "--f4", "--f5", "--f6", "--f7"]
    assert (merged["milestone_anchor_id"], unpacked["kw1"]) == ("M1", ["SK1", "mode_a"])
    assert ("description" in tax._compact_skill_entry({"description": "Desc long " * 6, "enable_mcp_tools": True, "source_layer": "staging", "sector": "OTHER"}, "BUILD", mode=0), len(tax._compact_script_entry({"classes": ["A", "B", "C", "D"], "cli_flags": flags8}, mode=3)["cli_flags"]), "enable_subagent_tools" in tax._compact_agent_entry({"tools": ["t1"], "enable_write_tools": True, "description": "Ag"}, mode=0)) == (True, 6, True)
    dom00 = json.loads(tax._build_dom00_json({"docs_and_setup_index": {"d.md": {"relative_path": "p/" + ("x" * 4800), "sha256": "a" * 64, "size_bytes": 1}}}, "1.0.0-Generation", "1.0.0-Generation", "M1", {}))
    assert "size_bytes" not in dom00["docs_and_setup_index"]["d.md"]


def test_c033_registry_metadata_skills_routes_and_session_state(tmp_path: Path) -> None:
    """[C-033][C-039][W4] Copre parse_skill/agent_metadata_impl, routes, audit e session_state."""
    m1 = tax.parse_skill_metadata_impl("---\nname: NK-Test\nversion: 1.0.0\nenable_mcp_tools: yes\ntools:\n  - read_file\nrouting_keywords:\n  - alpha\n  - beta\ncli_scripts: a.py, b.py\npriority_keywords: [\"p1\", \"p2\"]\n---\nBody\n")
    m2 = tax.parse_skill_metadata_impl("No frontmatter\n<yaml_metadata_card>\nrole_identity: \"Spec\"\ndomain_id: \"DOM-02\"\nversion: \"1.0.0-Generation\"\nsector: \"SPEC\"\nenable_mcp_tools: true\ntools: [read_file, write_file]\n</yaml_metadata_card>\n")
    _, flags = tax._collect_add_argument_flags(ast.parse('def f(p):\n    p.add_argument("--alpha", "--json", "--bad!")\n    add_argument("--beta")\n    other("--skip")\n'))
    assert (m1["routing_keywords"], m2["tools"], flags) == (["alpha", "beta"], ["read_file", "write_file"], {"--alpha", "--beta", "--json"})

    for raw_ag, exp_ag in _AGENT_META_CASES:
        parsed_ag = tax.parse_native_agent_metadata_impl(raw_ag)
        assert (parsed_ag["enable_write_tools"], parsed_ag["enable_subagent_tools"], parsed_ag["enable_mcp_tools"], parsed_ag["tools"]) == exp_ag

    mmap, valid = {"DOM-01": "mode_a", "DOM-03": "mode_c"}, ("mode_a", "mode_b", "mode_c", "mode_d")
    hub_md = tmp_path / "hub.md"
    hub_md.write_text("---\nname: NK-Orchestrator\ndashboard_node: Hub\nrouting_keywords: [\"alpha\"]\n---\n", encoding="utf-8")
    empty_ws = tmp_path / "empty_ws"
    (empty_ws / "nk_genome").mkdir(parents=True)
    (empty_ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"skills_index": {"NK-B": {"domain_id": "DOM-03", "sector": "BUILD", "native_subagent": "NK-Builder-Agent", "routing_keywords": ["kw"]}}}), encoding="utf-8")
    fb_routes = rc.NKRegistryIndexer(workspace_root=empty_ws)._collect_staged_skill_routes(mmap, valid)
    ws_b = tmp_path / "ws_b"
    sk_dir = ws_b / ".agents" / "skills" / "NK-Builder"
    sk_dir.mkdir(parents=True)
    kw32, kw33 = "a" * 32, "b" * 33
    (sk_dir / "SKILL.md").write_text(f"---\nname: NK-Builder\ndomain_id: DOM-03\nrouting_keywords: [\"{kw32}\", \"{kw33}\"]\n---\n", encoding="utf-8")
    disp = rc.NKRegistryIndexer(workspace_root=ws_b).build_intent_dispatch_table()
    assert (rc._skill_mode_from_parsed({"read_only": True, "default_mode": "mode_b"}, "DOM-03", mmap, valid), rc._extract_skill_route_tuple("NK-Orchestrator", hub_md, "DOM-01", mmap, valid), len(fb_routes) >= 1, kw32 in disp and kw33 not in disp) == ("mode_d", None, True, True)
    for sk_n, dom_i, meta_i, exp_sub in _SUBAGENT_RESOLVE_CASES:
        assert tax.resolve_skill_native_subagent_impl(sk_n, dom_i, meta_i) == exp_sub

    ws = tmp_path / "reg_extra"
    (ws / ".agents" / "skills" / "Sk1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "SkDel").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "Sk1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "Sk1" / "SKILL.md").write_text("p" * 300, encoding="utf-8")
    (ws / ".agents" / "skills" / "SkDel" / "SKILL.md").write_text("d", encoding="utf-8")
    (ws / ".staging" / ".agents" / "skills" / "Sk1" / "SKILL.md").write_text("s" * 300, encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/skills/SkDel/SKILL.md"]), encoding="utf-8")
    (ws / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "_internal" / "pkg" / "sub.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_tracking" / "internal_integrity_index.json").write_text(json.dumps({"files": {"scripts/_internal/pkg/sub.py": {"kind": "internal", "sha256": "0" * 64}}}), encoding="utf-8")
    idx = rc.NKRegistryIndexer(workspace_root=ws, stage_dir=ws / ".staging")
    sk_map = idx._collect_priority_skills()
    orch_out: set[str] = set()
    ss._extract_cids_from_orch_node([["c2"]], orch_out)
    assert (len(rc._audit_forbidden_agent_tools("NK-Specifier-Agent", ["run_command"])), "SkDel" not in sk_map, len(idx._verify_internal_integrity())) == (1, True, 1)


def test_c035_symbol_extractor_polyglot_and_pagerank() -> None:
    """[C-035] Copre SymbolExtractor (inheritance, async, AnnAssign, pass2), PolyglotExtractor e PersonalizedPageRank."""
    src = (
        "import os as operating_sys\nfrom pathlib import Path as PPath\nMAX_N: int = 5\n"
        "class Base:\n    def ping(self) -> int:\n        return 1\n\nclass Box(Base):\n"
        "    domain_id: str = 'DOM-01'\n    class Inner:\n        pass\n"
        "    async def run(self, p: PPath, /, *args: str, b: Base | None = None, **kw: object) -> Base:\n"
        "        LOCAL = 3\n        self.ping()\n        helper()\n        return helper()\n\ndef helper() -> int:\n    return MAX_N\n"
    )
    tree, warns = rs.ResilientParser.parse_safe(src, filename="src/box.py")
    ext = SymbolExtractor("src/box.py", src.splitlines(keepends=True))
    ext.visit(tree)
    edge_types = [e.edge_type for e in ext.graph.edges]
    ext_p2 = SymbolExtractor("m.py", ["PASS2 = 1\n"])
    ext_p2._extraction_pass = 2
    ext_p2.visit(ast.parse("PASS2 = 1\n").body[0])
    assert (warns, "src/box.py:Box.Inner" in ext.graph.nodes, ext.graph.nodes["src/box.py:MAX_N"].symbol_type, "src/box.py:Box.LOCAL" not in ext.graph.nodes) == ([], True, SymbolType.CONSTANT, True)
    assert ("m.py:PASS2" not in ext_p2.graph.nodes, EdgeType.INHERITANCE in edge_types, "helper" in ext.scope_calls.get("src/box.py:Box.run", set())) == (True, True, True)

    js = "/* multi\nline comment */\n// single\nexport abstract class SubPanel extends BasePanel {\n  render() { return 1; }\n}\nexport const fetchAsync = async <T>(a: number): Promise<T> => {\n  return callHelper<T>(a);\n};\n"
    js_nodes = PolyglotExtractor.extract_symbols("src/sub.tsx", js)
    js_edges, js_calls = PolyglotExtractor.extract_call_edges("src/sub.tsx", js, nodes=js_nodes)
    assert ([n.name for n in js_nodes], "callHelper" in js_calls.get("src/sub.tsx:fetchAsync", set()), js_edges) == (["SubPanel", "fetchAsync"], True, [])

    pr = rs.PersonalizedPageRank.compute(ext.graph, target_symbol_ids={"src/box.py:helper"})
    g2 = SymbolGraph()
    for nid in ("A", "B"):
        g2.add_node(SymbolNode(id=nid, name=nid, symbol_type=SymbolType.FUNCTION, module_path="m.py", line_start=1, line_end=2))
    g2.add_edge(SymbolEdge(source_id="A", target_id="B", edge_type=EdgeType.CALL, weight=1.0))
    step_vec = rs.PersonalizedPageRank._step_ppr(g2, ["A", "B"], {"A": 0, "B": 1}, [1.0, 0.0], [0.4, 0.6], [1.0, 0.0], 0.85)
    assert (pr.converged, pr.ranked_symbols[0][0], step_vec == pytest.approx([0.66, 0.34])) == (True, "src/box.py:helper", True)


def test_c035_polyglot_slicing_render_tiers_and_skill_adapter(
    rich_render_graph: SymbolGraph, tmp_path: Path
) -> None:
    """[C-035] Copre map_rendering tiers/STE100/caps, PageRank, Polyglot TSX/CSS/HTML e SkillAdapter."""
    long_sig = "def very_long_fn(alpha: int, beta: int, gamma: int, delta: int, eps: int, zeta: int, eta: int) -> dict[str, list[tuple[int, str, bool]]]:"
    empty_out, _ = rs.render_two_tier_map_impl(tmp_path, SymbolGraph(), {}, set(), 512)
    out_1024, tok_1024 = rs.render_two_tier_map_impl(tmp_path, rich_render_graph, {"scripts/mod_0.py:Cls0": 0.9}, {"scripts/mod_0.py:Cls0"}, 1024)
    out_full, _ = rs.render_two_tier_map_impl(tmp_path, rich_render_graph, {}, set(), 960)
    _, tok_tiny = rs.render_two_tier_map_impl(tmp_path, rich_render_graph, {}, set(), 128)
    assert ("..." in rs.compact_sig_for_ste100_impl(long_sig, max_words=10), empty_out == "# REPO-MAP (AST Snapshot)\n", tok_tiny <= 128) == (True, True, True)
    assert ("Moduli Secondari" in out_full, "cls" in out_1024.lower()) == (True, True)
    assert (len(rs._compact_remaining_dir_lines({"pkg": ["a.py", "b.py", "c.py", "d.py"]}, "h\n", [], 20)), "[TRUNCATED:" in rs._truncate_with_marker("w1 w2 w3 w4 w5 w6\n" * 6, 16)[0]) == (1, True)
    assert rs.PersonalizedPageRank.compute(SymbolGraph()).iterations == 0

    _, tsx_calls = PolyglotExtractor.extract_call_edges("src/Card.tsx", "export function Badge() { return null; }\nexport const Card = (p: any) => (<Badge />);\n")
    assert (len(PolyglotExtractor.extract_symbols("src/ui.css", ".btn { color: red; }\n")), "Badge" in tsx_calls.get("src/Card.tsx:Card", set())) == (1, True)
    assert (PolyglotExtractor.extract_call_edges("src/empty.js", "// empty\n"), "gTs" in PolyglotExtractor.extract_call_edges("src/plain.ts", "export function fTs() { return gTs(); }\n")[1].get("src/plain.ts:fTs", set())) == (([], {}), True)


def test_c035_graduated_skill_adapter_budgets() -> None:
    """[C-035] Copre i budget token GraduatedSkillAdapter per profilo/modalita."""
    assert GraduatedSkillAdapter.get_token_budget("NK-Scribe-Memory", "generation_mode_a") == 0
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "generation_mode_c") == 512
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "carbon_mode_b") == 1500
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "argon_mode_a") == 4000
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "vibe") == 256
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "fast") == 512
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "auto") == 1024


def test_c036_c037_facade_resolver_cache_stamps_and_edges(racy_facade_ws: SimpleNamespace, tmp_path: Path) -> None:
    """[C-036][C-037] Copre lazy facade resolver, nested methods, racy-mtime SHA-256 invalidation e cache edges."""
    _, _, _, deps = gen.extract_python_module_symbols(racy_facade_ws.fac, "scripts/racy_facade.py", racy_facade_ws.fac.read_text(encoding="utf-8"), root_dir=racy_facade_ws.ws)
    cfg = am.RepoMapConfig(max_tokens=1024, polyglot=False, cache_enabled=True, cache_dir=str(tmp_path / "c.json"))
    gen.RepoMapGenerator.generate(root_dir=racy_facade_ws.ws, config=cfg)
    for target, txt in ((racy_facade_ws.top_file, "def top_bravo() -> int:\n    return 2\n"), (racy_facade_ws.dep_file, "def dep_bravo() -> int:\n    return 2\n")):
        st = target.stat()
        target.write_text(txt, encoding="utf-8", newline="\n")
        os.utime(target, ns=(st.st_mtime_ns, st.st_mtime_ns))
    res2 = gen.RepoMapGenerator.generate(root_dir=racy_facade_ws.ws, config=cfg)
    assert (gen.internal_deps_still_valid({"internal_deps": deps}), len(am.query_symbol_subgraph("dep_alpha", root=racy_facade_ws.ws)["callers"]) >= 1, "top_bravo" in res2.content, "dep_bravo" in res2.content) == (False, True, True, True)

    dep_st = racy_facade_ws.dep_file.stat()
    _, (cur_m, cur_s, cur_h) = gen.read_and_stamp_file(racy_facade_ws.dep_file)
    old_ns = time.time_ns() - 10_000_000_000
    os.utime(racy_facade_ws.dep_file, ns=(old_ns, old_ns))
    stamp_vals = {"cur_m": cur_m, "old_ns": old_ns, "cur_s": cur_s, "float_s": float(cur_s), "cur_h": cur_h}
    assert gen.are_internal_deps_fresh([[str(racy_facade_ws.dep_file), dep_st.st_mtime_ns, dep_st.st_size]]) is False
    for mk, sk, hv_arg, mul_cat, exp_v in _STAMP_VALID_CASES:
        assert gen.is_file_stamp_valid(racy_facade_ws.dep_file, stamp_vals[mk], stamp_vals[sk], stamp_vals.get(hv_arg, hv_arg), cached_at_ns=time.time_ns() * mul_cat) is exp_v

    ws_n = tmp_path / "fac_nested"
    npkg = ws_n / "scripts" / "_internal" / "nest_pkg"
    npkg.mkdir(parents=True)
    (npkg / "__init__.py").write_text("", encoding="utf-8")
    (npkg / "dep.py").write_text("class ClsA:\n    def meth_inner(self) -> int:\n        return 1\nclass ClsB:\n    def other_inner(self) -> int:\n        return 2\n", encoding="utf-8")
    (npkg / "mid.py").write_text('_LAZY_EXPORT_MAP = {"ClsA": (".dep", "ClsA")}\n', encoding="utf-8")
    fac_n = ws_n / "scripts" / "fac_lazy.py"
    fac_n.write_text("from _internal.nest_pkg.mid import ClsA\n", encoding="utf-8")
    n_names = {n.name for n in gen.extract_python_module_symbols(fac_n, "scripts/fac_lazy.py", fac_n.read_text(encoding="utf-8"), root_dir=ws_n)[0]}
    assert ("ClsA" in n_names, "meth_inner" in n_names, "ClsB" not in n_names) == (True, True, True)

    dir_p, fparent = tmp_path / "dir_as_cache", tmp_path / "file_parent"
    dir_p.mkdir()
    fparent.write_text("x", encoding="utf-8")
    assert (am.AtomicCacheManager.load_safe(dir_p, max_retries=1), am.AtomicCacheManager.save_atomic({"x": 1}, fparent / "fail.json", max_retries=1)) == (None, False)
    gen.extract_python_module_symbols(racy_facade_ws.fac_e, "scripts/fac_edge.py", racy_facade_ws.fac_e.read_text(encoding="utf-8"), root_dir=racy_facade_ws.ws_e)
    rep_poly = gen.RepoMapGenerator.generate(root_dir=racy_facade_ws.ws_e, config=am.RepoMapConfig(max_tokens=1024, polyglot=True, cache_enabled=False))
    assert ("Btn" in rep_poly.content, am.query_symbol_subgraph("", root_dir=racy_facade_ws.ws_e)["found"], am.query_symbol_subgraph("Btn", root_dir=racy_facade_ws.ws_e)["found"]) == (True, False, True)


def test_c036_c037_subgraph_query_generator_and_cache_mgr(
    subgraph_ws: SimpleNamespace, tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-035][C-036][C-037][W1][W2d3] Copre subgraph lanes filter, staging scripts, AtomicCacheManager e linker."""
    res_st = gen.RepoMapGenerator.generate(root_dir=subgraph_ws.ws_st, config=am.RepoMapConfig(max_tokens=512, polyglot=True, cache_enabled=True))
    diag_skipped = not (isolated_nk_env / "nk_sys_tmp" / "nk_diagnostics").exists()
    with pytest.raises(Exception):
        am.SymbolNode(id="a.py:x", name="x", symbol_type="INVALID_ENUM", module_path="a.py", line_start=1, line_end=1)
    snap = am.export_markdown_snapshot(subgraph_ws.ws_l, tmp_path / "repo_map_snap.md", max_tokens=800)
    for sym, exp_f in (("lane_nested_fn", False), ("src_lanes_fn", True), ("app_lanes_fn", True)):
        assert am.query_symbol_subgraph(sym, root_dir=subgraph_ws.ws_l)["found"] is exp_f
    assert ("src_lanes_fn" in snap.content, "stg_only_sym" in res_st.content, diag_skipped, am.estimate_tokens("")) == (True, True, True, 0)
    assert (len(am.query_symbol_subgraph("tsHelper", root_dir=subgraph_ws.ws_p)["callers"]) >= 1, len(am.query_symbol_subgraph("run_task", root_dir=subgraph_ws.ws_p)["callees"]) >= 1) == (True, True)

    fparent = tmp_path / "fparent_snap"
    fparent.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        am.export_markdown_snapshot(tmp_path, fparent / "fail_snap.md")
    assert am.AtomicCacheManager.save_atomic({"bad": object()}, tmp_path / "bad_c.json") is False
    seen_delays: List[Any] = []
    monkeypatch.setattr(am, "atomic_write_json", lambda _p, _pl, **kw: seen_delays.append(kw["delays"]) or (True, None))
    assert (am.AtomicCacheManager.save_atomic({"ok": 1}, tmp_path / "c_ok.json", max_retries=3), seen_delays[0] == pytest.approx([0.01, 0.02, 0.03])) == (True, True)

    ws_c = tmp_path / "subq_mk"
    (ws_c / "scripts").mkdir(parents=True)
    mod_f = ws_c / "scripts" / "a.py"
    mod_f.write_text("def real_fn() -> int:\n    return 1\n", encoding="utf-8")
    sub_real = am.query_symbol_subgraph("real_fn", root=ws_c)
    _, (mt, sz, sh) = gen.read_and_stamp_file(mod_f)
    cache_p = am.AtomicCacheManager.get_default_cache_path(ws_c)
    entry = {"abs_path": str(mod_f.resolve()), "mtime_ns": mt, "size": sz, "sha256": sh, "cached_at_ns": time.time_ns(), "nodes": [{"id": "scripts/a.py:cached_only_fn", "name": "cached_only_fn", "symbol_type": "FUNCTION", "module_path": "scripts/a.py", "line_start": 1, "line_end": 2}], "edges": [], "scope_calls": {}, "internal_deps": []}
    cache_p.write_text(json.dumps({"version": "BAD_VER", "files": {"scripts/a.py": entry}}), encoding="utf-8")
    bad_v = am.query_symbol_subgraph("cached_only_fn", root=ws_c)["found"]
    cache_p.write_text(json.dumps({"version": am.CACHE_SCHEMA_VERSION, "files": {"scripts/a.py": entry}}), encoding="utf-8")
    assert ("def " in sub_real["definitions"][0]["signature"], bad_v, am.query_symbol_subgraph("cached_only_fn", root=ws_c)["found"]) == (True, False, True)


def test_c035_c037_ast_mapper_cli_resilient_parser_and_memory_edges(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-035][C-037][C-038][W2c1] Copre ast_guard_validator --repo-map CLI, scaffolder main, ResilientParser e memory_3tier."""
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "scripts" / "sample.py").write_text("def alpha() -> int:\n    return 1\n", encoding="utf-8")
    mapper, scaff = load_nk_script_module("ast_guard_validator"), load_nk_script_module("nk_session_bootstrap")

    capsys.readouterr()

    snap_p = tmp_path / "out.md"
    mapper.main(["--root", str(tmp_path), "--repo-map", "--snapshot-out", str(snap_p), "--json"])
    out_j = capsys.readouterr().out
    payload = json.loads(out_j[out_j.index("{") :])
    mapper.main(["--root", str(tmp_path), "--repo-map", "--max-tokens", "750"])
    out_plain = capsys.readouterr().out
    mapper.main(["--root", str(tmp_path), "--snapshot-out", str(tmp_path / "s2.md"), "--mode", "auto"])
    out_snap_auto = capsys.readouterr().out
    rc_ok = scaff.main(["--scaffold-external", "--name", "DryOk", "--target", str(tmp_path / "DryOk"), "--dry-run", "--json"])
    rc_bad = scaff.main(["--scaffold-external", "--name", "Bad.", "--target", str(tmp_path / "x")])
    assert (snap_p.is_file(), "token_count" in payload, "alpha" in out_plain, "Snapshot saved" in out_snap_auto, rc_ok, rc_bad != 0) == (True, True, True, True, 0, True)

    empty_tree, empty_warns = rs.ResilientParser.parse_safe("")
    tree, warns = rs.ResilientParser.parse_safe("x = 1\ndef broken(:\n    pass\n# comment\ndef ok():\n    return 2\n", filename="k.py")
    by_name = {getattr(n, "name", ""): n for n in getattr(tree, "body", [])}
    ok_fn = by_name["ok"]
    assert (empty_warns, len(warns) >= 1, "broken" in by_name, ok_fn.lineno > 3) == ([], True, True, True)

    mem_dir = tmp_path / "m3_edge"
    t1 = m3_sc.Tier1CoreMemory()
    assert (t1.get_token_usage("NONEXISTENT_DOM_XYZ"), t1.get_token_usage(m3_ec.NK_DOMAINS[0]) >= 0) == (0, True)
    with pytest.raises(ValueError):
        m3_ec.consolidate_similar_episodes(threshold=1.5, base_dir=mem_dir)
    with m3_ec.ThreeTierMemoryEngine(base_dir=mem_dir) as eng:
        eng.append_episode(m3_ec.MemoryEpisode(episode_id="ep1", domain=m3_ec.NK_DOMAINS[0], title="Alpha Title", content="alpha body content", tags=["alpha"]))
        assert eng.recall_hybrid(m3_ec.NK_DOMAINS[0], "completelyunrelatedtokenxyz") == []


def test_c038_c039_scaffolder_templates_and_sbfl_bridge(bootstrap_ws: Path, tmp_path: Path) -> None:
    """[C-038][C-039][W3][W_D3] Copre templates.py helpers, scaffolder confinement, handoff checkpoint e SBFL."""
    import _internal.external_project_scaffolder as sc_mod

    py_proj = json.loads(sc_tpl.build_nk_project_json("DemoApp", "python"))
    fs_proj = json.loads(sc_tpl.build_nk_project_json("DemoApp", "fullstack"))
    assert (py_proj["backend_dir"], fs_proj["frontend_dir"], "__version__" in sc_tpl.build_package_init_content("DemoApp")) == ("src", "frontend", True)
    for tpl, key_file, has_inits in (("python", "pytest.ini", True), ("node-ts", "package.json", False), ("fullstack", "frontend/src/App.tsx", True)):
        _, files_t, inits_t = sc_tpl.build_template_spec("DemoApp", tmp_path / "DemoApp", tpl)
        assert (key_file in files_t, bool(inits_t) is has_inits) == (True, True)
    with pytest.raises(ValueError):
        sc_tpl.build_nk_project_json("DemoApp", "rust")
    with pytest.raises(ValueError):
        sc_tpl.build_template_spec("DemoApp", tmp_path / "DemoApp", "rust")

    proj_dir = tmp_path / "DemoApp"
    sc = sc_mod.ExternalProjectScaffolder("DemoApp", proj_dir, dry_run=True)
    assert (sc.scaffold()["status"], sc.scaffold(dry_run=False)["status"], (proj_dir / "nk_genome" / "implementation_plan.md").is_file()) == ("DRY_RUN", "SUCCESS", True)
    for fn, args in ((sc_mod.ExternalProjectScaffolder, ("Bad/../Name", tmp_path / "x")), (sc._assert_safe_child_path, (tmp_path,)), (sc_mod.ExternalProjectScaffolder, ("InsideHub", sc.hub_root / "sub")), (sc_mod.ExternalProjectScaffolder, ("demo", Path(sc_mod._workspace_root) / "NK_External_Projects" / "demo"))):
        with pytest.raises(ValueError):
            fn(*args)

    cp = load_nk_script_module("nk_session_handoff").record_fsm_checkpoint(turn=1, gate_status="PASS", milestone_id="NK-GEN-5.2.0", root=bootstrap_ws, conversation_id="cid_h")
    mat = sbfl_cm.CoverageMatrix(["a.py:1", "a.py:2"], ["t1", "t2", "t3", "t4"], [[1, 0], [1, 1], [0, 1], [0, 0]], [1, 0, 1, 0])
    recs = [sm.CoverageRecord(test_id="t1", passed=False, executed_statements=["a.py:1", "a.py:2"])]
    best, ranked, _ = sbfl_cm.rank_bridge_coverage(recs, preferred_locations=[("a.py", 2)])
    assert (cp["passed"], mat.get_spectrum("a.py:1") == sm.SpectrumCounts(n_ef=1, n_ep=1, n_nf=1, n_np=1), best.statement if best else None, len(ranked)) == (True, True, "a.py:2", 2)


def test_c031_c038_mission_hub_contracts_dag_and_ledger(
    mission_hub_ws: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031][C-038] Copre contracts validation, DAG teamwork/swarm CLI e mission ledger tamper/replan."""
    for fn, kw, exc_t in (
        (mh_ct.MissionBudgetV1, {"max_fanout": 4}, mh_ct.ContractValidationError),
        (mh_ct.DynamicAgentSpecV1, {"name": "NK-Dyn-T", "role_description": "R", "skill": "NK-Python-Async-Builder", "EnableMCPTools": True}, mh_ct.ContractValidationError),
        (mh_ct.validate_cli_input_path, {"input_path": Path.home() / ".gemini" / "x.json"}, mh_ct.SecurityConfinementError),
    ):
        with pytest.raises(exc_t):
            fn(**kw)

    kdir = tmp_path / "kdir"
    k_ok = mh_ct.load_or_create_key_atomic(kdir, lambda _d: contextlib.nullcontext())
    assert k_ok == mh_ct.load_or_create_key_atomic(kdir, lambda _d: contextlib.nullcontext())
    assert (mh.validate_mission_brief(mission_hub_ws.br_r1)["valid"], len(mh.compute_dag_waves(mission_hub_ws.br_ok.nodes)), len(mh.build_wave_capsules(mission_hub_ws.br_ok, 0))) == (False, 2, 1)

    nodes4 = tuple(mh.DAGNodeV1(node_id=f"n{i}", title=f"N{i}", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=(f"src/f{i}.py",)) for i in range(4))
    with pytest.raises(mh.MissionValidationError, match="cap 3"):
        mh.emit_wave_workflow_args(mh.MissionBriefV1(mission_id="m4", goal="G", nodes=nodes4, effort_regime="R2"), 0)

    brief_f = tmp_path / "brief_mh_cli.json"
    brief_f.write_text(json.dumps(mission_hub_ws.br_ok.to_dict()), encoding="utf-8")
    assert mh.run_mission_cli_args(SimpleNamespace(action="validate", repo_root=str(tmp_path), root=str(tmp_path), lane_id="l1", mission_id="mh-cli-1", input=str(brief_f), json=True)) == 0

    s1 = mh_lb.init_mission(mission_hub_ws.repo, mission_hub_ws.br_led)
    mh_lb.append_event(mission_hub_ws.repo, "mh-led-1", "a", "ESCALATE_MODEL_PRO", "IN_PROGRESS", error_sig="ERR1")
    mh_lb.publish_note(mission_hub_ws.repo, "mh-led-1", "auth", "top", "msg", refs=("r1",))
    k_led = mh_lb.get_runtime_hmac_key()
    mdir = mh_lb.resolve_mission_dir(mission_hub_ws.repo, "mh-led-1")
    ev0 = mh_lb.load_verified_events(mission_hub_ws.repo, "mh-led-1")[0].to_dict()
    with pytest.raises(mh_lb.LedgerTamperError):
        mh_lb._verify_event_record({**ev0, "hmac_sig": "0" * 64}, 1, mh_lb.GENESIS_HASH, "mh-led-1", k_led, mdir.parent.name)
    evs = [{"node_id": "a", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "ADR-INVARIANT"}] * 3
    rep = mh_lb.compute_targeted_replan({"nodes": {"a": {"status": "FAILED", "depends_on": []}, "b": {"status": "VERIFIED_DONE", "depends_on": ["a"]}}}, "a")
    assert (s1["mission_id"], mh_lb.detect_stall_or_cycle(evs, window=2)["action"], mh_lb.check_token_budget(10, 0)["status"], rep["preserved_nodes"]) == ("mh-led-1", "ADR_AMENDMENT_REQUIRED", "HALT", ["b"])

    monkeypatch.setenv("NK_MISSION_HMAC_KEY", "short")
    with pytest.raises(mh_ct.SecurityConfinementError):
        mh_lb.get_runtime_hmac_key()


def test_c035_ast_repo_mapper_generator_abi_and_render(
    rich_render_graph: SymbolGraph, tmp_path: Path
) -> None:
    """[C-035] Copre export ABI generator (EdgeType, is_temp_workspace, render_*_module_impl e build_map)."""
    ws = tmp_path / "bm_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "bm.py").write_text("def bm_fn() -> int:\n    return 1\n", encoding="utf-8")
    mod0 = [n for n in rich_render_graph.nodes.values() if n.module_path == "scripts/mod_0.py"]
    emp_n = [n for n in rich_render_graph.nodes.values() if n.module_path == "src/empty.py"]
    con_n = [rich_render_graph.nodes["src/const.py:C1"]]
    exp_cls = gen.render_expanded_module_impl("scripts/mod_0.py", mod0)
    exp_con = gen.render_expanded_module_impl("src/const.py", con_n)
    cmp_cls = gen.render_inline_compact_module_impl("scripts/mod_0.py", mod0)
    cmp_emp = gen.render_inline_compact_module_impl("src/empty.py", emp_n)
    cmp_con = gen.render_inline_compact_module_impl("src/const.py", con_n)
    built = gen.RepoMapGenerator.build_map(ws, am.RepoMapConfig(max_tokens=512, polyglot=False, cache_enabled=False))
    non_tmp_g3 = (Path("C:/__non_temp_g3__"), Path("/__non_temp_g3__"))[os.name != "nt"]
    assert (gen.EdgeType is EdgeType, gen.is_temp_workspace(tmp_path), gen.is_temp_workspace(non_tmp_g3)) == (True, True, False)
    assert ("Cls0" in exp_cls, "C1" in exp_con, "class Cls0" in cmp_cls, "class EmptyCls" in cmp_emp, "symbols" in cmp_con, "bm_fn" in built.content) == (True, True, True, True, True, True)


def test_c031_c038_facade_getattr_mission_dir_eol_and_deleted_manifest(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-038] Copre ast_guard_validator.__getattr__, get_mission_base_dir, sha256_eol_matches e parse_deleted_files_manifest."""
    import _internal.nk_transcript_tools as ntt_int
    import _internal.quality_baseline_manager as qbm

    agv = load_nk_script_module("ast_guard_validator")
    with pytest.raises(AttributeError):
        getattr(agv, "_no_such_agv_symbol_g3")
    base_dir = mh_lb.get_mission_base_dir()
    lf_f, crlf_f = tmp_path / "eol_lf.py", tmp_path / "eol_crlf.py"
    lf_f.write_bytes(b"a = 1\n")
    crlf_f.write_bytes(b"a = 1\r\n")
    sha_lf = hashlib.sha256(b"a = 1\n").hexdigest()
    lst_m, dct_m = tmp_path / "del_list.json", tmp_path / "del_dict.json"
    lst_m.write_text('[" a.py ", " "]', encoding="utf-8")
    dct_m.write_text('{"deleted_files": ["b.py"]}', encoding="utf-8")
    bad_m1, bad_m2, bad_m3 = tmp_path / "bad1.json", tmp_path / "bad2.json", tmp_path / "bad3.json"
    bad_m1.write_text("{bad", encoding="utf-8")
    bad_m2.write_text('{"other": []}', encoding="utf-8")
    bad_m3.write_text("[123]", encoding="utf-8")
    for bad_p in (tmp_path, bad_m1, bad_m2, bad_m3):
        with pytest.raises(ValueError):
            qbm.parse_deleted_files_manifest(bad_p)
    assert (callable(agv.ASTGuardValidator), base_dir == (isolated_nk_env / "nk_sys_tmp" / "nk_mission_hub").resolve()) == (True, True)
    assert (ntt_int.sha256_eol_matches(lf_f, sha_lf), ntt_int.sha256_eol_matches(crlf_f, sha_lf), ntt_int.sha256_eol_matches(lf_f, "0" * 64), ntt_int.sha256_eol_matches(tmp_path / "miss.py", sha_lf), ntt_int.sha256_eol_matches(lf_f, "not_hex")) == (True, True, False, False, False)
    assert (qbm.parse_deleted_files_manifest(tmp_path / "miss_del.json"), qbm.parse_deleted_files_manifest(lst_m), qbm.parse_deleted_files_manifest(dct_m)) == ([], ["a.py"], ["b.py"])


def test_c035_c085_rsi_engine_is_converged_and_verify_convergence(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-035][C-085] Copre RSIConvergenceEngine.is_converged e verify_convergence (rami True e False)."""
    from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine, RSIDefectVector

    _ = isolated_nk_env
    v_ok = RSIDefectVector(tests_passed=4, tests_total=4)
    v_fail = RSIDefectVector(tests_passed=3, tests_failed=1, tests_total=4)
    v_unm = RSIDefectVector(tests_passed=4, tests_total=4, unmeasured_components=["dast"])
    assert (RSIConvergenceEngine.is_converged(v_ok), RSIConvergenceEngine.is_converged(v_fail), RSIConvergenceEngine.is_converged(v_unm)) == (True, False, False)

    ws = tmp_path / "rsi_conv_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".agents").mkdir()
    (ws / "nk_tracking").mkdir()
    (ws / "scripts" / "ok.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text("# NK\n", encoding="utf-8")
    (ws / "nk_tracking" / "quality_baseline.json").write_text('{"_version": "1.0.0-Generation"}', encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    rep_ok = {"tests_passed": 2, "tests_failed": 0, "tests_total": 2, "status": "PASS"}
    res_ok = eng.verify_convergence(root_dir=ws, run_pytest=False, profile="ste100_rsi", test_report=rep_ok)
    (ws / "orphan.tmp").write_text("x", encoding="utf-8")
    res_bad = eng.verify_convergence(root_dir=ws, run_pytest=False, profile="ste100_rsi", test_report=rep_ok)
    assert (res_ok["passed"], res_ok["status"], res_bad["passed"], res_bad["status"] == "REFINING") == (True, "CONVERGED_OPTIMAL", False, True)


def test_c038_healing_snapshot_resolve_candidate_and_create(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-038] Copre _resolve_snapshot_candidate e create_snapshot/rollback (relativo, assoluto e traversal)."""
    from _internal.healing_snapshot_rollback import HealingSnapshotManager, _resolve_snapshot_candidate

    _ = isolated_nk_env
    repo = tmp_path / "hs_repo"
    (repo / "scripts").mkdir(parents=True)
    tgt = repo / "scripts" / "x.py"
    tgt.write_text("X = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("OUT = 1\n", encoding="utf-8")
    assert (_resolve_snapshot_candidate("scripts/x.py", repo), _resolve_snapshot_candidate(tgt.resolve(), repo)) == (tgt.resolve(), tgt.resolve())
    for bad_item in ("../outside.py", outside, repo):
        with pytest.raises(ValueError):
            _resolve_snapshot_candidate(bad_item, repo)
    mgr = HealingSnapshotManager(lane_id="l_g3_hs", repo_root=repo)
    sid = mgr.create_snapshot(["scripts/x.py"])
    tgt.write_text("X = 99\n", encoding="utf-8")
    rb = mgr.rollback(sid)
    mgr.cleanup(sid)
    assert rb.get(str(tgt.resolve())) is True
    assert tgt.read_text(encoding="utf-8") == "X = 1\n"


def test_c038_scaffolder_write_file_modes_and_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-038] Copre _write_scaffold_file edges, fsync_data=False e OSError su directory collision."""
    import _internal.external_project_scaffolder as sc_mod

    sc = sc_mod.ExternalProjectScaffolder("ScApp", tmp_path / "ScApp", dry_run=False)
    fsync_seen, orig_aw = [], sc_mod.atomic_write_text
    def _spy_aw(p: Path, txt: str, **kw: Any) -> Any:
        fsync_seen.append(kw.get("fsync_data"))
        kw.setdefault("delays", (0.0,))
        return orig_aw(p, txt, **kw)
    monkeypatch.setattr(sc_mod, "atomic_write_text", _spy_aw)
    cr1, sk1, sk2, cr2 = [], [], [], []
    noop_sym = lambda _p: False
    sc._write_scaffold_file("a.txt", "v1", is_retrofit=False, is_dry_run=False, is_force=False, skip_sym=noop_sym, created_files=cr1, skipped_existing=[])
    sc._write_scaffold_file("a.txt", "v2", is_retrofit=True, is_dry_run=False, is_force=True, skip_sym=noop_sym, created_files=[], skipped_existing=sk1)
    sc._write_scaffold_file("a.txt", "v2", is_retrofit=False, is_dry_run=False, is_force=False, skip_sym=noop_sym, created_files=[], skipped_existing=sk2)
    sc._write_scaffold_file("a.txt", "v2", is_retrofit=False, is_dry_run=False, is_force=True, skip_sym=noop_sym, created_files=cr2, skipped_existing=[])
    assert (cr1, fsync_seen[0], sk1, sk2, cr2, (tmp_path / "ScApp" / "a.txt").read_text("utf-8")) == (["a.txt"], False, ["a.txt"], ["a.txt"], ["a.txt"], "v2")
    (tmp_path / "ScApp" / "b.txt").mkdir(parents=True, exist_ok=True)
    with pytest.raises(OSError):
        sc._write_scaffold_file("b.txt", "x", is_retrofit=False, is_dry_run=False, is_force=True, skip_sym=noop_sym, created_files=[], skipped_existing=[])


def test_c031_pre_invocation_l0_context_summary_and_confirm_fallback(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031] Copre _strip_xml_wrapper_fast (<CONTEXT_SUMMARY>), _load_verified_l0_gate e confirm fallback."""
    from _internal.nk_common.session_grant_store import sign_l0_gate_payload, verify_session_grant
    from _internal.nk_hook_gate import pre_invocation_l0 as l0

    hooks_d, repo, cid, h64 = isolated_nk_env / "nk_hooks_env", tmp_path / "l0_repo", "cid_l0_fb", "b" * 64
    repo.mkdir()
    assert l0._strip_xml_wrapper_fast("<CONTEXT_SUMMARY>vecchio</CONTEXT_SUMMARY><USER_REQUEST>avvia</USER_REQUEST>") == "avvia"
    assert l0._strip_xml_wrapper_fast("<CONTEXT_SUMMARY>vecchio</CONTEXT_SUMMARY>ciao") == "ciao"

    gate_p = hooks_d / f"l0_gate_{cid}.json"
    signed_ok = sign_l0_gate_payload({"gate_mode": "GATE", "fsm_state": "AWAIT_CONFIRM", "turn_prompt_sha256": h64, "ts": time.time(), "ttl_seconds": 300.0}, repo_root=repo, conv_id=cid)
    gate_p.write_text(json.dumps(signed_ok), encoding="utf-8")
    assert (l0._load_verified_l0_gate(str(gate_p), None, conv_id=cid, repo_root=str(repo)) is not None, l0._load_verified_l0_gate(str(gate_p), "c" * 64, conv_id=cid, repo_root=str(repo)) is None) == (True, True)
    tp = tmp_path / "tp_conf.jsonl"
    tp.write_text('{"type":"USER_INPUT","content":"procedi"}\n', encoding="utf-8")
    st_ok: Dict[str, Any] = {"l0_pending_confirm_sha": ""}
    l0._maybe_grant_on_confirm_turn(str(tp), str(hooks_d), cid, str(repo), "procedi", st_ok)
    assert verify_session_grant(repo, cid)["valid"] is True

    signed_echo = sign_l0_gate_payload({"gate_mode": "ECHO", "fsm_state": "AWAIT_CONFIRM", "turn_prompt_sha256": h64, "ts": time.time(), "ttl_seconds": 300.0}, repo_root=repo, conv_id="cid_echo")
    (hooks_d / "l0_gate_cid_echo.json").write_text(json.dumps(signed_echo), encoding="utf-8")
    st_echo: Dict[str, Any] = {"l0_pending_confirm_sha": "stale_sha"}
    l0._maybe_grant_on_confirm_turn(str(tp), str(hooks_d), "cid_echo", str(repo), "procedi", st_echo)
    assert (l0._load_confirm_fallback_gate(str(hooks_d), "cid_echo", str(repo)), st_echo["l0_pending_confirm_sha"]) == ((None, ""), "")


def test_c031_c033_session_grant_plan_sha_and_mcp_hardening(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-033] Copre plan_sha256 session_grant_store, handlers_core parsers e token_broker CAS."""
    from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key
    from _internal.nk_common.session_grant_store import issue_session_grant, verify_session_grant
    from _internal.nk_sovereign_mcp import handlers_core as hc_mcp, token_broker as tb_mcp

    _ = isolated_nk_env
    repo, cid, up_sha, pl_sha = tmp_path / "mcp_h_repo", "cid_g3_mcp", "a" * 64, "d" * 64
    repo.mkdir()
    issue_session_grant(repo, cid, up_sha, pl_sha)
    assert (verify_session_grant(repo, cid, expected_plan_sha256=pl_sha)["valid"], verify_session_grant(repo, cid, expected_plan_sha256="e" * 64)["reason"], verify_session_grant(repo, cid, expected_plan_sha256="bad")["reason"]) == (True, "plan_sha256_mismatch", "plan_sha256_mismatch")

    r_tail_bad = hc_mcp._handle_preflight_status({"action": "grant_status", "tail_limit": True}, repo, cid)
    r_tail_ok = hc_mcp._handle_preflight_status({"action": "grant_status", "tail_limit": "5"}, repo, cid)
    r_sync_bad = hc_mcp._handle_staging_and_scribe({"action": "registry_sync", "sync_staging": "yes"}, repo, cid)
    assert (hc_mcp._parse_tail_limit(None), hc_mcp._parse_tail_limit(0), hc_mcp._parse_tail_limit("x"), r_tail_bad["reason"], r_tail_ok["status"], r_sync_bad["reason"]) == (10, None, None, "invalid_tail_limit", "OK", "invalid_sync_staging")

    rep_k = ensure_report_signing_hmac_key(repo_root=repo)
    cas_hit = tb_mcp._verify_head_cas_locked(repo, cid, "l1", "TIER_B", pl_sha, 0, rep_k)
    cas_miss = tb_mcp._verify_head_cas_locked(repo, cid, "l1", "TIER_B", pl_sha, 9, rep_k)
    with pytest.raises(ValueError):
        tb_mcp._build_stdin_promo_payload("reason", cid, pl_sha, 30, {}, True, rep_k, repo_root=repo)
    assert (cas_hit is None, (cas_miss or {}).get("reason", "").startswith("commit_train_cas_conflict:")) == (True, True)


def test_c031_scope_checker_match_except_and_type_params() -> None:
    """[C-031] Copre match/case isolato, except handler restore/state e type_params PEP 695."""
    from _internal.ast_guard_validator import scope_checker as sc

    src = (
        "def f(v, cond, Base):\n"
        "    b_ex, d_ex = 1, 2\n"
        "    del d_ex\n"
        "    match v:\n"
        "        case 1:\n"
        "            mx = 1\n"
        "        case _ if cond:\n"
        "            my = 2\n"
        "    match v:\n"
        "        case 1:\n"
        "            return mx\n"
        "        case _:\n"
        "            mz = 3\n"
        "    try:\n"
        "        pass\n"
        "    except Exception as ex_u:\n"
        "        _ = ex_u\n"
        "    except ValueError as b_ex:\n"
        "        _ = b_ex\n"
        "    except TypeError as d_ex:\n"
        "        _ = d_ex\n"
        "    except KeyError as fut_ex:\n"
        "        _ = fut_ex\n"
        "    _ = fut_ex\n"
        "    fut_ex = 9\n"
        "    class Box[T](Base[T]):\n"
        "        pass\n"
        "    type Ali[U] = list[U]\n"
        "    return (my, mz, b_ex, ex_u, d_ex, Box, Ali, fut_ex)\n"
    )
    chk = sc.ScopeIntegrityChecker(set())
    chk.visit(ast.parse(src))
    syms, seen_pb = [v.symbol_name for v in chk.violations], []
    chk2 = SimpleNamespace(visit=lambda _n: None, _bind_name_in_current_scope=lambda pb: seen_pb.append(pb), scope_stack=[])
    sc.visit_match_impl(chk2, ast.parse("match 1:\n case pat_x if 1:\n  _ = pat_x\n").body[0])
    assert (syms, seen_pb) == (["fut_ex", "ex_u", "d_ex"], ["pat_x"])


def test_c031_dead_code_guard_lazy_and_cross_module(tmp_path: Path) -> None:
    """[C-031] Copre helper dead_code_guard, lazy export map, import relativi e single return True."""
    from _internal.ast_guard_validator import dead_code_guard as dcg

    repo = tmp_path / "dc_repo"
    pkg = repo / "scripts" / "pkg"
    pkg.mkdir(parents=True)
    init_p, mod_p, cal_p = pkg / "__init__.py", pkg / "_mod.py", repo / "scripts" / "caller.py"
    init_s = "_LAZY_EXPORT_MAP: dict = {'helper': ('_mod', 'helper')}\n__all__: list[str] = ['helper']\n"
    mod_s = "def helper():\n    return _priv()\ndef _priv():\n    return 1\ndef dead_fn():\n    return 2\n"
    cal_s = "from pkg import helper\nx = helper()\n"
    init_p.write_text(init_s, encoding="utf-8")
    mod_p.write_text(mod_s, encoding="utf-8")
    cal_p.write_text(cal_s, encoding="utf-8")
    viols = dcg.find_dead_new_code_violations(
        [(mod_p, "", mod_s), (cal_p, "", cal_s), (init_p, "", init_s)],
        prod_items=[(mod_p, mod_s), (cal_p, cal_s), (init_p, init_s)],
        workspace_root=repo,
    )
    ex_t = ast.parse("try:\n pass\nexcept Exception:\n '''d'''\n pass\n return True\n").body[0].handlers[0]
    ex_f = ast.parse("try:\n pass\nexcept Exception:\n return False\n").body[0].handlers[0]
    assert ([v.symbol_name for v in viols], dcg._is_single_return_true(ex_t), dcg._is_single_return_true(ex_f)) == (["dead_fn"], True, False)
    assert (dcg._is_non_test_prod_script("scripts/a.py"), dcg._is_non_test_prod_script("tests/test_a.py"), dcg._is_non_test_prod_script("scripts/a_test.py")) == (True, False, False)
    assert (dcg._resolve_rel_import_pkg("scripts/pkg/sub.py", 1), dcg._resolve_rel_import_pkg("scripts/pkg/sub.py", 2), dcg._resolve_rel_import_pkg("a.py", 5)) == ("pkg", "scripts", "")
    assert "pkg" in dcg._mod_match_tokens("scripts/pkg/__init__.py", "__init__")


def test_c031_qbm_lane_floors_and_ratchet_recalibration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-031] Copre lane floor detection, validazioni scalari ricalibrazione e gate regressioni."""
    import quality_baseline_manager as qbm_facade
    import _internal.quality_baseline_manager as qbm
    from _internal.quality_baseline_manager import ratchet_helpers as rh

    repo = tmp_path / "qbm_repo"
    lane_root = repo / ".staging" / "lanes" / "l1"
    lane_t, lane_tr, lane_mf = lane_root / "tests", lane_root / "nk_tracking", lane_root / "nk_genome" / "configs" / "tensor_rsi"
    for d in (lane_t, lane_tr, lane_mf):
        d.mkdir(parents=True)
    (lane_t / "test_g0_p0_fast.py").write_text("def test_p():\n assert True\n", encoding="utf-8")
    (lane_mf / "test_grid_manifest.json").write_text('{"G0_P0": 1}', encoding="utf-8")
    bl_v41, bl_ext = lane_tr / "quality_baseline.json", repo / "ext_bl.json"
    bl_v41.write_text(json.dumps({"schema_version": "4.1", "project_profile": "hub_lean", "metrics": {"sast_critical_violations": 0}}), encoding="utf-8")
    bl_ext.write_text(json.dumps({"schema_version": "4.2", "project_profile": "external_app", "metrics": {}}), encoding="utf-8")

    regs: List[Dict[str, Any]] = [{"metric": "a"}]
    rh._append_unique_regressions(regs, [{"metric": "a"}, {"metric": "b"}, {"metric": ""}])
    captured: Dict[str, Any] = {}

    def _fake_upd(path: str, metrics: Dict[str, Any], **kw: Any) -> dict:
        captured["metrics"], captured["kw"] = metrics, kw
        return {"status": "UPDATED", "verdict": "PASS"}

    monkeypatch.setattr(qbm_facade, "update_baseline_metrics", _fake_upd)
    recal_ok = rh._build_and_apply_recalibration(str(bl_v41), 850, False, 5.0, 91.5, _fake_upd, monkeypatch_density=0.25, reason="fix")
    recal_bad = rh._build_and_apply_recalibration(str(bl_v41), 850, False, -1.0, 91.5, _fake_upd)
    recal_cov = rh._build_and_apply_recalibration(str(bl_v41), 850, False, 5.0, 10.0, _fake_upd)
    assert (qbm._extract_lane_from_path(str(bl_v41)), qbm._extract_lane_from_path("nk_tracking/q.json"), qbm._resolve_lane_baseline_cand(repo, "l1") == bl_v41, qbm._resolve_lane_baseline_cand(repo, None) is None) == ("l1", None, True, True)
    assert (qbm.resolve_effective_floors(str(bl_v41))[3], len(regs), rh._check_nonneg_durations_gate({"pytest_duration_s": -1.0})["status"], rh._check_nonneg_durations_gate({"pytest_duration_s": 1.0})) == (True, 3, "REJECTED", None)
    assert (rh._resolve_recal_profile_floors_and_ceil(str(bl_ext))[2], rh._resolve_recal_profile_floors_and_ceil(str(bl_v41))[2]) == (qbm.V4_2_PYTEST_DURATION_CEIL, qbm.LEAN_KERNEL_PYTEST_DURATION_CEIL)
    assert (recal_ok["status"], recal_bad["status"], recal_cov["status"], captured["metrics"]["monkeypatch_density"], captured["kw"]["reason"]) == ("UPDATED", "REJECTED", "REJECTED", 0.25, "fix")


def test_c038_dast_shell_guard_mount_and_playwright_c6(tmp_path: Path) -> None:
    """[C-038] Copre parser shell DAST, assert_no_node_modules_mutation_cmd, _mount_script_into_overlay e Playwright C6."""
    from _internal import dast_sandbox_runner as dsr
    from _internal.dast_sandbox_runner import playwright_c6_runner as pw_c6

    segs = dsr._split_shell_chain_quote_aware('echo "a&&b" && npm test || true; ls')
    seq_ops = dsr._split_cmd_sequence_ops(["echo", "ok", "&&", "pytest"])
    for bad_cmd in (["node", "-e", "fs.rmSync('node_modules')"], ["sh", "-c", "rm -rf node_modules"]):
        with pytest.raises(ValueError):
            dsr.assert_no_node_modules_mutation_cmd(bad_cmd)
    dsr.assert_no_node_modules_mutation_cmd(["pytest", "-q"])

    ov, stg, sb_d = tmp_path / "ov", tmp_path / "stg", tmp_path / "sb"
    for d in (ov / "scripts", stg / "scripts", sb_d / "scripts"):
        d.mkdir(parents=True)
    stg_s, hold_s, ext_s = stg / "scripts" / "s.py", ov / "scripts" / "hold.py", tmp_path / "poc.py"
    for p in (stg_s, hold_s, ext_s):
        p.write_text("x=1\n", encoding="utf-8")
    (sb_d / "poc.py").write_text("old=1\n", encoding="utf-8")
    sb = SimpleNamespace(sandbox_dir=sb_d, copy_file=lambda s, r: (sb_d / r).write_text("x=1\n", encoding="utf-8"))
    with pytest.raises(ValueError):
        dsr._mount_script_into_overlay(sb, hold_s, ov, stg, "builder", None, ("scripts/hold.py",))
    r_stg = dsr._mount_script_into_overlay(sb, stg_s, ov, stg, "standard", None, ())
    r_ext = dsr._mount_script_into_overlay(sb, ext_s, ov, stg, "standard", None, ())

    cfg = {"service_workers": "block", "chromium_args": ["--headless"], "allowed_origin": "http://127.0.0.1:8123", "allowed_ws_origin": "ws://127.0.0.1:8123"}
    ctx_ok = SimpleNamespace(new_page=lambda: SimpleNamespace(on=lambda ev, fn: None, goto=lambda u, **kw: SimpleNamespace(status=200)))
    cbs: Dict[str, Any] = {}
    ctx_err = SimpleNamespace(new_page=lambda: SimpleNamespace(on=lambda ev, fn: cbs.__setitem__(ev, fn), goto=lambda u, **kw: cbs["pageerror"]("js_boom")))
    res_ok = pw_c6._navigate_and_eval_c6(ctx_ok, "http://127.0.0.1:8123/", 8123, cfg, 500)
    res_err = pw_c6._navigate_and_eval_c6(ctx_err, "http://127.0.0.1:8123/", 8123, cfg, 500)
    assert (len(segs), len(seq_ops), dsr._is_shell_switch_flag("-e"), dsr._is_shell_switch_flag("/path/x"), dsr._norm_bin_name("C:\\bin\\npm.CMD")) == (4, 2, True, False, "npm")
    assert (r_stg[0], r_ext[0].startswith("_nk_poc_"), dsr._resolve_hub_repo_root().is_dir(), pw_c6._infer_loopback_port("http://127.0.0.1:8123")) == ("scripts/s.py", True, True, 8123)
    assert (pw_c6._extract_response_status(SimpleNamespace(status=True)), res_ok["status"], res_err["status"], res_err["page_errors"] == ["js_boom"]) == (None, "PASS", "FAIL", True)


def test_c039_sbfl_budget_trimming_and_summary_parsers(tmp_path: Path) -> None:
    """[C-039] Copre budget context trimming around fault_lno, UTF-8 BOM slice e parser summary pytest."""
    src_f = tmp_path / "bom_mod.py"
    src_f.write_bytes(b"\xef\xbb\xbfa = 1\nb = 2\n")
    raw_lines = [f"{i}: val_{i} = '{'x' * 24}'" for i in range(45, 56)]
    kept = sm._fit_slice_to_token_budget("bom_mod.py:50", 0.9, raw_lines, 80, fault_lno=50)
    top_pair, bot_pair, nil_pair = list(raw_lines[:3]), list(raw_lines[:3]), list(raw_lines[:3])
    sm._pop_farthest_context_line(top_pair, 47)
    sm._pop_farthest_context_line(bot_pair, 45)
    sm._pop_farthest_context_line(nil_pair, None)
    out_log = "tests/a.py::test_1 PASSED\n=== 12 passed, 2 failed in 0.45s ===\n"
    assert ("a = 1" in sm._resolve_slice_source_text("bom_mod.py", [tmp_path]), sm._resolve_slice_source_text("miss.py", [tmp_path])) == (True, "")
    assert (sm._line_num_or_default("12: x", 99), sm._line_num_or_default("bad", 99), "50:" in kept["slice"]) == (12, 99, True)
    assert (len(top_pair), len(bot_pair), len(nil_pair)) == (2, 2, 2)
    assert (sm._path_suffix_matches("./a/b.py", "b.py"), sm._path_suffix_matches("x_b.py", "b.py"), sm._extract_summary_count(out_log, "passed"), sm._extract_summary_count(out_log, "failed")) == (True, False, 12, 2)


def test_c032_stop_evidence_patch_notes_and_lock_refreeze(tmp_path: Path) -> None:
    """[C-032] Copre PATCH_NOTES anchor fallback, _init_anchor_mid_state e lock_refreeze coherence check."""
    from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
    from _internal.nk_hook_gate import stop_evidence as se
    from _internal.win32_2pc_engine import lock_refreeze as lr_fz

    r_pn, r_def = tmp_path / "r_pn", tmp_path / "r_def"
    (r_pn / "nk_genome").mkdir(parents=True)
    (r_def / "nk_genome").mkdir(parents=True)
    (r_pn / "nk_genome" / "PATCH_NOTES.md").write_text("---\nmilestone_anchor_id: M-321\n---\n", encoding="utf-8")
    (r_def / "nk_genome" / "PATCH_NOTES.md").write_text("milestone_anchor_id: NK-ACS-AUTO\n", encoding="utf-8")
    st_auto = se._init_anchor_mid_state({"milestoneId": "NK-ACS-AUTO"}, 0)
    st_cust = se._init_anchor_mid_state({"milestoneId": "M-900"}, 1)
    m_pn = se._stop_read_anchor_meta([r_def, r_pn], {}, conv_id=None, default_turn=1)
    m_fb = se._stop_read_anchor_meta([r_def], {}, conv_id=None, default_turn=1)

    repo = tmp_path / "lr_repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    tf = repo / "tests" / "test_a.py"
    tf.write_text("def test_a():\n assert True\n", encoding="utf-8")
    lf_p = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(lf_p, repo / "tests", {"test_a.py": compute_lf_sha256(tf)})
    coh_ok = lr_fz.is_explicitly_promoted_lock_coherent(repo, "oracle_lock.json", ["nk_tracking/oracle_lock.json", "tests/test_a.py"], [])
    coh_miss = lr_fz.is_explicitly_promoted_lock_coherent(repo, "oracle_lock.json", ["tests/test_a.py"], [])
    coh_del = lr_fz.is_explicitly_promoted_lock_coherent(repo, "oracle_lock.json", ["nk_tracking/oracle_lock.json"], ["tests/test_a.py"])
    ref_noop = lr_fz.refreeze_impacted_locks_atomic(repo, ["nk_tracking/oracle_lock.json", "tests/test_a.py"], [], pre_lock_valid=True, has_valid_gov_token=False)
    assert (st_auto[1], st_auto[2], st_cust[0], m_pn[0], m_fb[0]) == ("NK-ACS-AUTO", 0, "M-900", "M-321", "NK-ACS-AUTO")
    assert (coh_ok, coh_miss, coh_del, ref_noop) == (True, False, False, [])


def test_c040_appsec_doctor_install_paths_and_tristate(tmp_path: Path) -> None:
    """[C-040] Copre tool lookup dir, tristate payload UNVERIFIED/FAIL/PASS e install_appsec_tools."""
    doc = load_nk_script_module("nk_appsec_doctor")
    tdir = tmp_path / "tools"
    tdir.mkdir()
    exe_p = tdir / ("bandit.exe" if os.name == "nt" else "bandit")
    exe_p.write_text("", encoding="utf-8")
    hit = doc._find_valid_tool_in_dir(str(tdir), ("bandit.exe", "bandit"))
    miss = doc._find_valid_tool_in_dir("", ("bandit",))
    core_miss = {t: {"available": t != "bandit", "status": "MISSING" if t == "bandit" else "OK"} for t in doc._CORE_TOOLS}
    rep_unv = doc._build_env_report_payload("nt", False, None, core_miss, {"ruff": {"status": "OK"}})
    np_dry = doc._build_noop_install_result(True, ["bandit"], [["pip"]], [])
    np_pass = doc._build_noop_install_result(False, [], [], [])

    def _run_mixed(cmd: List[str], **_kw: Any) -> SimpleNamespace:
        if "semgrep" in str(cmd):
            raise OSError("boom")
        return SimpleNamespace(returncode=1 if "gitleaks" in str(cmd) else 0, stdout="ok", stderr="")

    acts, any_fail = doc._run_planned_install_actions(
        [{"tool": "bandit", "cmd": ["pip"]}, {"tool": "gitleaks", "cmd": ["winget", "gitleaks"]}, {"tool": "semgrep", "cmd": ["semgrep"]}],
        _run_mixed,
    )
    out_fail = doc._resolve_install_outcome(acts, [], ["bandit"], any_fail)
    out_unv = doc._resolve_install_outcome([], ["manual"], ["bandit"], False)
    out_pass = doc._resolve_install_outcome([{"tool": "bandit"}], [], [], False)
    inst_res = doc.install_appsec_tools(
        {"os": "posix", "missing_core": ["bandit"], "core": {"semgrep": {}}},
        confirm_install=True, dry_run=False, isatty_fn=lambda: True,
        which_fn=lambda _x: None, run_fn=lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="ok", stderr=""),
    )
    assert (bool(hit), miss, rep_unv["status"], rep_unv["passed"], np_dry["passed"], np_pass["passed"]) == (True, None, "UNVERIFIED", None, None, True)
    assert (any_fail, len(acts), out_fail[1], out_unv[1], out_pass[1], inst_res["status"]) == (True, 3, False, None, True, "PASS")


def test_c033_storage_capsule_handlers_and_snapshot_args(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] Copre storage_and_capsule recovery/profile flash, handlers_core parsers e snapshot args."""
    from _internal import healing_snapshot_rollback as hsr
    from _internal.nk_sovereign_mcp import handlers_core as hc_mcp

    _ = isolated_nk_env
    t2_p, bkp_d, tmp_f, dst_f = tmp_path / "episodes.jsonl", tmp_path / "bkp", tmp_path / "x.tmp", tmp_path / "dst.json"
    bkp_d.mkdir()
    ep_line = m3_sc.MemoryEpisode(episode_id="ep1", domain="core", title="t", content="c").model_dump_json() + "\n"
    t2_p.write_text("{corrupt\n", encoding="utf-8")
    (bkp_d / "episodes.jsonl.bak_1").write_text(ep_line, encoding="utf-8")
    rec = m3_sc.load_tier2_raw_impl(t2_p, backup_dir=bkp_d)
    with pytest.raises(OSError):
        m3_sc._write_tmp_fsync_and_replace(tmp_f, dst_f, "abc", lambda _s, _d: (_ for _ in ()).throw(OSError("deny")))
    eng = SimpleNamespace(tier1=m3_sc.Tier1CoreMemory(token_cap=m3_sc.TIER1_TOKEN_CAP_CARBON, profile="generation"), get_tier2_episodes=lambda _d: [])
    prof_out = m3_sc._sync_tier1_profile_and_items(eng, "flash")

    repo = tmp_path / "hc_repo"
    repo.mkdir()
    unv_i = hc_mcp._extract_unverified_info({"appsec": {"status": "UNVERIFIED", "passed": None}})
    r_bad_act = hc_mcp._handle_preflight_status({"action": "bogus"}, repo, "cid_g3_hc")
    r_bad_stg = hc_mcp._handle_staging_and_scribe({"action": "bogus"}, repo, "cid_g3_hc")
    r_bad_tl = hc_mcp._handle_preflight_status({"action": "grant_status", "tail_limit": 2000}, repo, "cid_g3_hc")
    mgr_z = hsr._instantiate_snapshot_mgr_from_args(lambda: "zero_arg", SimpleNamespace(lane_id="l1", repo_root=repo))
    mgr_k = hsr._instantiate_snapshot_mgr_from_args(lambda lane_id, repo_root: (lane_id, repo_root), SimpleNamespace(lane_id="l1", repo_root=repo))
    assert (m3_sc._normalize_tier1_profile("flash"), m3_sc._normalize_tier1_profile(" "), len(rec), tmp_f.exists(), prof_out) == ("standard", None, 1, False, "standard")
    assert (eng.tier1.token_cap, unv_i[0], hc_mcp._parse_registry_sync_flag({"sync_staging": "bad"})[1], hc_mcp._parse_registry_sync_flag({"sync_staging": True})[0]) == (m3_sc.TIER1_TOKEN_CAP, True, "invalid_sync_staging", True)
    assert (r_bad_act["reason"], r_bad_stg["reason"], r_bad_tl["reason"], mgr_z, mgr_k[0]) == ("unsupported_action:bogus", "unsupported_staging_action:bogus", "invalid_tail_limit", "zero_arg", "l1")


def test_c035_ast_repo_mapper_stamp_and_render_branches(tmp_path: Path) -> None:
    """[C-035] Copre _resolve_lane_scripts_cand, is_file_stamp_valid e render_expanded_module_impl function/empty."""
    f_p = tmp_path / "stamp_f.py"
    f_p.write_bytes(b"def f(): return 1\n")
    _txt, (mt, sz, sha) = gen.read_and_stamp_file(f_p)
    fn_n = SymbolNode(id="src/fn_only.py:fn_x", name="fn_x", symbol_type=SymbolType.FUNCTION, module_path="src/fn_only.py", line_start=1, line_end=2, signature="def fn_x() -> int")
    exp_fn = gen.render_expanded_module_impl("src/fn_only.py", [fn_n])
    exp_emp = gen.render_expanded_module_impl("src/none.py", [])
    old_t = int(time.time_ns()) - 10_000_000_000
    assert (gen._resolve_lane_scripts_cand(tmp_path, "l1") == (tmp_path / ".staging" / "lanes" / "l1" / "scripts"), gen._resolve_lane_scripts_cand(None, "l1") is None) == (True, True)
    assert (gen.is_file_stamp_valid(f_p, mt, sz, sha, old_t), gen.is_file_stamp_valid(f_p, mt, sz, "0" * 64, None), gen.is_file_stamp_valid(tmp_path / "miss.py", mt, sz, sha), gen.is_file_stamp_valid(f_p, mt, sz, "", None)) == (True, False, False, False)
    assert ("def fn_x() -> int" in exp_fn, "src/none.py" in exp_emp) == (True, True)


def test_c031_vsr_amendment_intake_and_tier_rank(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031] Copre router_core ADR amendment re-raise, mission_intake _max_tier e envelope_builder _seed_and_apply_intake."""
    from _internal.vibe_sprint_router import envelope_builder as eb, mission_intake as mi, router_core as rc_vsr

    with pytest.raises(ValueError):
        rc_vsr._re_raise_if_amendment_or_warn(ValueError("ADR_AMENDMENT_REQUIRED: mod"))
    monkeypatch.setattr(rc_vsr, "_persist_l0_gate_state", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("adr_amendment_required: cli")))
    cli_ok = rc_vsr._persist_l0_for_cli_or_err("p", {}, SimpleNamespace(meta_prompt_gate=False), None, None)
    cli_fail = rc_vsr._persist_l0_for_cli_or_err("p", {}, SimpleNamespace(meta_prompt_gate=True, json=True), None, 0)
    cli_out = capsys.readouterr().out

    cat = {"missions": {"M1_NEW_APP": {"default_mode": "mode_b", "target_tier": "TIER_B"}}}
    m_vibe = mi.apply_catalog_mission_defaults("M1_NEW_APP", explicit_mode=None, rec_mode="mode_c", execution_lane="ORCHESTRATED", catalog=cat, ux_mode="vibe", has_intake=True, current_tier="TIER_C")
    m_dir = mi.apply_catalog_mission_defaults("M1_NEW_APP", explicit_mode=None, rec_mode="mode_d", execution_lane="DIRECT_RO", current_tier="TIER_B")
    seed, _em, _cm = eb._seed_and_apply_intake(
        rc_vsr.VibeSprintRouter(), "crea app", {"recommended_mode": "mode_c", "effective_tier": "TIER_A", "tools_allowed": ["read_file"]},
        None, "CONFIRM", True, "crea app", "crea app", {}, ux_mode="vibe", intake_answers=None, refine_round=0,
    )
    assert (rc_vsr._re_raise_if_amendment_or_warn(ValueError("other")), cli_ok, cli_fail, "ADR_AMENDMENT_REQUIRED" in cli_out) == (False, True, False, True)
    assert (mi._norm_valid_tier("TIER_A"), mi._norm_valid_tier("NO"), mi._max_tier("TIER_B", "TIER_A"), mi._max_tier(None, "NO"), m_vibe) == ("TIER_A", None, "TIER_B", None, ("mode_b", "TIER_C"))
    assert (m_dir, seed["ux_mode"]) == (("mode_d", "TIER_B"), "vibe")


def test_c032_mission_hub_dyn_spec_escalate_and_budget(mission_hub_ws: SimpleNamespace) -> None:
    """[C-032] Copre _extract_dyn_spec_fields, _apply_escalated_efforts, all-waves error e _normalize_warn_ratio."""
    spec = mh_ct.DynamicAgentSpecV1.from_dict({
        "name": "NK-Dyn-A", "role_description": "R", "skill": "NK-Python-Async-Builder",
        "allowed_tools": ["read_file"], "enable_mcp_tools": False, "enable_subagent_tools": False,
    })
    bad_val = mh.validate_dynamic_agent_spec({"name": "NK-Dyn-B", "role_description": "R", "skill": "NK-Python-Async-Builder", "EnableMCPTools": True})
    esc_br = mh._apply_escalated_efforts(mission_hub_ws.br_ok, {"nodes": {mission_hub_ws.br_ok.nodes[0].node_id: {"effort": "pro"}}})
    st_done = {n.node_id: {"status": "VERIFIED_DONE"} for n in mission_hub_ws.br_ok.nodes}
    with pytest.raises(mh.MissionValidationError):
        mh._select_active_wave_idx(mission_hub_ws.br_ok, {"nodes": st_done}, None)
    with pytest.raises(mh_ct.ContractValidationError):
        mh_lb._assert_known_mission_node({"nodes": {}}, "missing", "m1")

    assert (spec.tools, bad_val["valid"], esc_br.nodes[0].effort, mh_ct.get_mission_hmac_key_path().is_absolute()) == (("read_file",), False, "pro", True)
    assert (mh_lb._normalize_warn_ratio(True), mh_lb._normalize_warn_ratio("bad"), mh_lb._normalize_warn_ratio(0.65), mh_lb.check_token_budget(70, 100, warn_ratio=0.65)["status"], mh_lb._assert_known_mission_node({"nodes": {"a": {"status": "PENDING"}}}, "a", "m1")) == (0.80, 0.80, 0.65, "WARN", "PENDING")


def test_c036_bmg_binop_outcomes_and_dominated_pruning(tmp_path: Path) -> None:
    """[C-036] Copre _match_binop str literal right, _count_outcome_stats, _load_pre_and_post_source e _greedy_dominated_nodeids."""
    from _internal import builder_mutation_gate as bmg
    from _internal.builder_mutation_gate import value_matrix as vm

    ws, stg = tmp_path / "bmg_ws", tmp_path / "bmg_stg"
    (ws / "scripts").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (ws / "scripts" / "x.py").write_text("x=1\n", encoding="utf-8")
    (stg / "scripts" / "x.py").write_text("x=2\n", encoding="utf-8")
    outs = [
        bmg.MutantOutcome(mutant_id="m1", operator="BinOpFlip", function_name="f", line_number=1, killed=True, exit_code=1, timed_out=False, duration_sec=0.1),
        bmg.MutantOutcome(mutant_id="m2", operator="BinOpFlip", function_name="f", line_number=2, killed=False, exit_code=0, timed_out=False, crashed=False, duration_sec=0.1),
    ]
    rep = bmg._build_final_gate_report("scripts/x.py", ["f"], [object(), object()], outs, False, 0.5, 0.2)
    src_pair = bmg._load_pre_and_post_source(ws, stg, "scripts/x.py", require_staged=False, overlay_staging=False)
    mv = vm.compute_marginal_values_and_dominated({"m1": ["t1", "<exit:1>"], "m2": ["t1", "t2"]}, ["t1", "t2", "t3", "<exit:2>"])

    assert (bmg._match_binop(ast.parse("1 + 'x'").body[0].value, None), bmg._match_binop(ast.parse("a + b").body[0].value, None), bmg._match_binop(ast.parse("Path('a') / 'b'").body[0].value, None)) == (None, "BinOpFlip", None)
    assert (rep.mutants_killed, rep.mutants_survived, rep.passed, src_pair) == (1, 1, True, ("x=1\n", "x=1\n"))
    assert (mv["marginal_values"], mv["dominated_nodeids"]) == ({"t1": 2, "t2": 0, "t3": 0}, ["t2", "t3"])


def test_c039_sbfl_preferred_reorder_nvme_ct_fp_and_grid_tia(tmp_path: Path) -> None:
    """[C-039] Copre matrix_engine BOM/tag parser, nvme_base_cache _collect_recursive_dir_stats e grid_tia test_to_grids."""
    from _internal.nk_common import grid_tia as gt, nvme_base_cache as nbc

    bom_pc = tmp_path / "pc.json"
    bom_pc.write_bytes(b'\xef\xbb\xbf{"pkg/a.py::10": 2, "bad": "x"}')
    repo = tmp_path / "nv_repo"
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "scripts" / "sub").mkdir(parents=True)
    (repo / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    fp = nbc._compute_base_head_fingerprint(repo, ("scripts",))
    mf = gt.load_grid_manifest(Path.cwd())
    t_map = gt._build_test_file_to_grids(mf)
    imp: set = set()
    gt._collect_test_file_grids("tests/test_g3_fast.py", t_map, imp)

    assert (sbfl_cm._parse_pass_counts_json(bom_pc)[("pkg/a.py", 10)], sbfl_cm._parse_coverage_records_json(tmp_path / "miss.json"), sbfl_cm._extract_nodeid_for_tag("tests/a.py::t1 ERROR", " ERROR"), sbfl_cm._extract_nodeid_for_tag("bad ERROR", " ERROR")) == (2, None, "tests/a.py::t1", None)
    assert (fp is not None, "scripts/sub" in (fp or {}).get("dirs", {}), ((fp or {}).get("commit_train") or {}).get("seq"), nbc._compute_base_head_fingerprint(tmp_path / "no_gov", ("scripts",)), "G3" in imp) == (True, True, 0, None, True)


def test_c034_adr_scan_skip_lanes_and_ext_canary_tsc_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-034] Copre adr_engine _should_skip_scan_entry lanes/deleted e canary_preswap _run_ext_mirror_smokes."""
    from _internal.adr_engine import invariants as adr_inv
    from _internal.win32_2pc_engine import canary_preswap as cp_w

    stg = tmp_path / ".staging"
    (stg / "lanes" / "l1").mkdir(parents=True)
    (stg / "sub" / "lanes").mkdir(parents=True)
    (stg / ".deleted_files.json").write_text("[]", encoding="utf-8")
    (stg / "sub" / "a.py").write_text("x = 1\n", encoding="utf-8")
    files_out: Dict[str, Any] = {}
    adr_inv._scan_dir_into_map(stg, set(), files_out, skip_lanes=True, is_staging=True)

    ext = tmp_path / "ext_app"
    (ext / "tests").mkdir(parents=True)
    (ext / "src").mkdir()
    (ext / "package.json").write_text("{}", encoding="utf-8")
    calls: List[str] = []
    monkeypatch.setattr(cp_w, "_run_ext_pytest_collect_smoke", lambda *_a: calls.append("py"))
    monkeypatch.setattr(cp_w, "_run_ext_tsc_smoke", lambda *_a: calls.append("tsc"))
    cp_w.run_external_tier_c_preswap_canary(
        ext,
        [(ext / "src" / "a.ts", "src/a.ts", ext / "src" / "a.ts", b"export const x = 1;\n"), (ext / "tests" / "test_x.py", "tests/test_x.py", ext / "tests" / "test_x.py", b"def test_x():\n    assert True\n")],
        (),
    )
    assert ("sub/a.py" in files_out, any(k.startswith("lanes") for k in files_out), ".deleted_files.json" in files_out) == (True, False, False)
    assert (cp_w._needs_ext_tsc_smoke([("tsconfig.json", b"")]), cp_w._needs_ext_tsc_smoke([("a.py", b"")]), calls) == (True, False, ["py", "tsc"])

    from _internal.nk_session_bootstrap import temp_gc_diag as tgd

    sent_d = tmp_path / "sent_gc"
    (sent_d / "empty_sub").mkdir(parents=True)
    (sent_d / "empty_sub" / ".gitkeep").write_text("", encoding="utf-8")
    keep_f = sent_d / "keep.txt"
    keep_f.write_text("ok", encoding="utf-8")
    rem_ok = tgd.clean_empty_sentinel_children(sent_d)
    rem_miss = tgd.clean_empty_sentinel_children(tmp_path / "missing_sent_gc")
    assert (rem_ok, rem_miss, (sent_d / "empty_sub").exists()) == ([keep_f], [], False)


def test_g3_fast_sc_ports_parsers_and_ext_norms(tmp_path: Path) -> None:
    """[C-035] Verify safe_cleanup_dev_servers port parsing, ext workspace norms, and netstat/ss line parsing."""
    import _internal.safe_cleanup_dev_servers as sc_mod

    assert sc_mod._append_valid_port([], 0) is False
    assert sc_mod.parse_ports_arg([object(), 8000], strict=False) == [8000]
    with pytest.raises(ValueError):
        sc_mod.parse_ports_arg([99999], strict=True)
    with pytest.raises(ValueError):
        sc_mod.parse_ports_arg("   ", strict=True)
    with pytest.raises(ValueError):
        sc_mod.parse_ports_arg([], strict=True)
    (tmp_path / "NK Proget" / "Locale").mkdir(parents=True)
    (tmp_path / "NK_External_Projects").mkdir()
    (tmp_path / "NK_Hub").mkdir()
    assert len(sc_mod._iter_external_workspace_norms(tmp_path / "NK_Hub")) >= 2
    assert sc_mod._parse_scan_line_pairs("TCP bad 0.0.0.0:0 LISTENING 123") == []
    assert sc_mod._parse_scan_line_pairs("TCP 127.0.0.1:bad 0.0.0.0:0 LISTENING 123") == []
    assert sc_mod._parse_scan_line_pairs("LISTEN 0 128") == []
    assert sc_mod._parse_scan_line_pairs('LISTEN 0 128 127.0.0.1:bad users:(("py",pid=9,fd=3))') == []
    assert sc_mod._parse_scan_line_pairs("OTHER LINE") == []


def test_g3_fast_sc_proc_info_workspace_and_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-035] Verify proc info readers, workspace path matchers, and POSIX target process filters."""
    import _internal.safe_cleanup_dev_servers as sc_mod

    assert sc_mod._safe_psutil_proc_exe(SimpleNamespace(exe=lambda: (_ for _ in ()).throw(PermissionError("deny")))) == ""
    self_info = sc_mod._read_linux_proc_info(os.getpid())
    assert self_info is None or isinstance(self_info, tuple)
    assert sc_mod._read_linux_proc_info(99999999) is None
    assert sc_mod._call_target_fn(lambda pid, ws: pid == 5, 5, tmp_path, True) is True
    assert sc_mod._matches_workspace_paths("sshd", "/usr/sbin/sshd", "", "", tmp_path) is False
    ext_ws = tmp_path / "NK_External_Projects" / "demo"
    ext_ws.mkdir(parents=True)
    monkeypatch.setattr(sc_mod, "_workspace_root", tmp_path / "NK_Hub")
    ext_real = os.path.realpath(str(ext_ws)).lower().replace("/", "\\")
    assert sc_mod._matches_workspace_paths("python", f"python {ext_real}/app.py", ext_real, "", None, strict_scope=False) is True
    assert sc_mod.is_target_workspace_process(0) is False
    monkeypatch.setattr(sc_mod, "_HAS_PSUTIL", False)
    monkeypatch.setattr(sc_mod.sys, "platform", "linux")
    assert sc_mod.is_target_workspace_process(99999999) is False
    assert sc_mod._query_win32_cim_processes([1234]) == {}


def test_g3_fast_sc_scan_netstat_and_terminate(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-035] Verify netstat/ss listener filtering, terminate sleep pacing, and cleanup text rendering."""
    import _internal.safe_cleanup_dev_servers as sc_mod

    ws = tmp_path / "sc_ws"
    ws.mkdir()
    cur = os.getpid()
    fake_ss = f'LISTEN 0 128 127.0.0.1:8000 users:(("py",pid={cur},fd=3))\nLISTEN 0 128 127.0.0.1:9999 users:(("py",pid=88888,fd=3))\n'
    assert sc_mod._scan_netstat_listening_pids(port_set={8000}, workspace_root=ws, platform_name="linux", run_sub_fn=lambda *_a, **_k: fake_ss) == set()
    monkeypatch.setattr(sc_mod.subprocess, "check_output", lambda *_a, **_k: "")
    assert sc_mod._scan_netstat_listening_pids(port_set={8000}, workspace_root=ws, platform_name="linux") == set()
    slept: List[float] = []
    assert sc_mod._terminate_target_pids({10, 20}, False, lambda p: p == 10, SimpleNamespace(sleep=slept.append)) == [10]
    assert slept == [0.3]
    sc_mod._print_cleanup_text([8000], {10, 20}, [10], True)
    sc_mod._print_cleanup_text([8000], {10, 20}, [10], False)
    out = capsys.readouterr().out
    assert "[DRY-RUN]" in out
    assert "ERRORE" in out


def test_g3_fast_sc_kill_tree_and_cli_ports(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-035] Verify kill_pid_tree POSIX fallback and CLI bad-port validation in JSON and text modes."""
    import _internal.safe_cleanup_dev_servers as sc_mod

    assert sc_mod._kill_single_child(SimpleNamespace()) is None
    bad_ps = SimpleNamespace(Process=lambda _p: (_ for _ in ()).throw(RuntimeError("boom")))
    assert sc_mod._kill_psutil_tree(bad_ps, 99999999) is False
    monkeypatch.setattr(sc_mod.os, "kill", lambda *_a: (_ for _ in ()).throw(ProcessLookupError()))
    assert sc_mod.kill_pid_tree(99999999, psutil_mod=bad_ps, platform_name="linux") is False
    assert sc_mod.main(["--ports", "bad_port", "--json"]) == 2
    out_j = json.loads(capsys.readouterr().out)
    assert out_j["status"] == "ERROR"
    assert sc_mod.main(["--ports", "bad_port"]) == 2


def test_g3_fast_hv_scope_metadata_and_faststat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-034] Verify handoff_verify overlay root resolution, metadata scan exclusions, and faststat fallback."""
    import tempfile

    assert hv._resolve_overlay_hub_root(tmp_path / ".staging" / "lanes" / "l1" / "scripts") == tmp_path
    ws = tmp_path / "hv_ws"
    (ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (ws / "nk_tracking" / "anchor" / "skip.txt").write_text("x", encoding="utf-8")
    (ws / "nk_tracking" / "active_context.md").write_text("x", encoding="utf-8")
    assert hv._scan_tracked_metadata(ws) == {}
    assert hv._scan_tracked_metadata(tmp_path / "missing_ws") == {}
    norm = os.path.realpath(str(ws)).lower().replace("/", "\\").rstrip("\\")
    sha16 = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    cache_path = Path(tempfile.gettempdir()) / "nk_diagnostics" / f"handoff_faststat_{sha16}.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("{bad", encoding="utf-8")
    try:
        assert hv._resolve_live_state_sha256(ws, lambda _r: "a" * 64) == ("a" * 64, "COLD_DEEP_HASH")
    finally:
        cache_path.unlink(missing_ok=True)
    assert hv._resolve_scope_candidate(tmp_path / "NK Proget" / "Online" / "app") is None
    monkeypatch.setattr(hv, "Path", lambda _x: SimpleNamespace(resolve=lambda: (_ for _ in ()).throw(OSError("bad"))))
    assert hv._resolve_scope_candidate("bad_path") is None
    assert hv._is_under_external_root(tmp_path, [tmp_path]) is False


def test_g3_fast_hv_anchor_tail_fallback_and_staging_sigs(tmp_path: Path) -> None:
    """[C-034] Verify handoff_verify anchor tail parsing, fallback prompt lookup, and staging drift matching."""
    emp, ws_only = tmp_path / "emp.jsonl", tmp_path / "ws_only.jsonl"
    emp.write_text("", encoding="utf-8")
    ws_only.write_text("   \n", encoding="utf-8")
    assert hv._read_anchor_tail_cid(emp) is None
    assert hv._read_anchor_tail_cid(ws_only) is None
    assert hv._inspect_anchor_tail(tmp_path, "bad!cid") == (None, False)
    proj, hub = tmp_path / "hv_p", tmp_path / "hv_h"
    (hub / "nk_tracking" / "handoff").mkdir(parents=True)
    fb = hub / "nk_tracking" / "handoff" / "next_session_prompt.md"
    fb.write_text("ok", encoding="utf-8")
    assert hv._find_fallback_prompt_file(proj, hub) == fb
    assert hv._find_fallback_prompt_file(proj, proj) is None
    assert hv._has_staging_drift([{"rel_path": ".staging/a.py", "sha256": "a" * 64}], {"staging_dirty": True, "staging_entries": [{"rel_path": ".staging/a.py", "sha256": "a" * 64}]}) is False
    assert hv._has_staging_drift([".staging/a.py"], {"staging_dirty": True, "staging_entries": [".staging/a.py"]}) is False


def test_g3_fast_hv_v2_firewall_drifts_and_pool(tmp_path: Path) -> None:
    """[C-034] Verify handoff_verify anchor corruption drift, V2 firewall violations, and envelope checks."""
    (tmp_path / "nk_tracking" / "anchor").mkdir(parents=True)
    (tmp_path / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text("{bad\n", encoding="utf-8")
    dr: List[str] = []
    hv._check_anchor_cid_drift(tmp_path, {}, "c1", (), dr)
    assert dr == ["ANCHOR_CORRUPTED"]
    assert hv._read_handoff_input(tmp_path, None, None, None, hub_root=tmp_path) == (None, "EMPTY_OR_MISSING_HANDOFF")
    assert hv._build_v2_repo_specs(tmp_path, {}, {"ecosystem_repos": ["not_dict"]}, {}) == []
    assert hv._resolve_session_start(tmp_path, "cid1", "", "cid1", None, {}, SimpleNamespace(_read_fastguard_session_start_ns=lambda _r, _c: 999), lambda _x: 0, lambda *_a: 0) == 999
    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda *_a, **_k: ([{"code": "AP-14"}], {}), lambda *_: [])["reason"] == "FIREWALL_VIOLATION"
    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda *_a, **_k: ([], {"v2_verified": True, "v2_mode": "PASSIVE_STANDBY"}), lambda *_: [{"code": "AP-12"}])["reason"] == "V2_PASSIVE_CONTENT_VIOLATION"
    assert hv._verify_v2_envelope(0.0, "x", {"payload": {}}, tmp_path, tmp_path, None, None, "prompt", lambda *_a, **_k: ([{"code": "AP-14"}], {}), lambda *_: [])["reason"] == "FIREWALL_VIOLATION"


def test_g3_opt_o7_dom06_validator_artifacts_and_size_budget(tmp_path: Path) -> None:
    """[C-085] Verifica O7: DOM-06.json espone artefatti validatore entro SHARD_MAX_BYTES (4700 B)."""
    from _internal.nk_session_handoff import registry_taxonomy as rt

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_keep.py").write_text("pass\n", encoding="utf-8")
    (tmp_path / "tests" / "test_del.py").write_text("pass\n", encoding="utf-8")
    idx = SimpleNamespace(stage_dir=tmp_path / ".staging", workspace_root=tmp_path, _load_staging_deleted_paths=lambda: {"tests/test_del.py"})
    full = {
        "version": "1.0.0-Generation", "release_version": "1.0.0-Generation", "milestone_anchor_id": "M-O7",
        "summary": {}, "domains": {"DOM-01": {"name": "D1", "skills": [], "scripts": []}},
        "skills_index": {}, "scripts_index": {}, "native_agents_index": {}, "docs_and_setup_index": {},
        "intent_dispatch_table": {
            "k1": {"domain_id": "DOM-01", "primary_agent": "A", "recommended_mode": "mode_c"},
            "k2": {"domain_id": "DOM-02", "primary_agent": "B", "recommended_mode": "mode_c"},
        },
    }
    _slim, shards = rt.build_shards_and_slim_manifest(idx, full)
    d06_raw = shards["DOM-06.json"]
    d06 = json.loads(d06_raw)
    arts = d06["artifacts"]
    assert arts["validator_charter"] == "nk_genome/validator/CHARTER.md"
    assert arts["validator_memories"] == "nk_genome/validator/memories.md"
    assert arts["calibration_manifest"] == "nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json"
    assert len(d06_raw.encode("utf-8")) <= rt.SHARD_MAX_BYTES
    assert d06["test_suites"] == ["test_keep.py"]
    assert list(json.loads(shards["DOM-01.json"])["intent_dispatch_table"].keys()) == ["k1"]
    assert len(_slim["shards"]) == 7 and "DOM-06" in _slim["shards"]
