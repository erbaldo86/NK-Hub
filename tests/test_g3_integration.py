# -*- coding: utf-8 -*-
"""Test Grid G3 Integration: C-032, C-034, C-037."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g3]


def _setup_boot_ws(base: Path) -> Path:
    ws = base / "ws"
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text(
        json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}}}),
        encoding="utf-8",
    )
    return ws


def _setup_manifest_hub(base: Path) -> tuple[Path, Path]:
    hub = base / "hub"
    sk_dir = hub / ".agents" / "skills" / "NK-Builder-Skill"
    ag_dir = hub / ".agents" / "agents" / "NK-Builder-Agent"
    sk_dir.mkdir(parents=True, exist_ok=True)
    ag_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text(
        '---\nname: "NK-Builder-Skill"\nversion: "1.0.0-Generation"\n'
        'domain_id: "DOM-03"\ntools: [read_file]\nenable_mcp_tools: false\n---\n# Builder\n',
        encoding="utf-8",
    )
    (ag_dir / "agent.md").write_text(
        '---\nname: "NK-Builder-Agent"\nversion: "1.0.0-Generation"\n'
        'domain_id: "DOM-03"\ntools: [read_file, write_file]\n'
        "enable_write_tools: true\nenable_subagent_tools: false\nenable_mcp_tools: false\n---\n# Agent\n",
        encoding="utf-8",
    )
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    sc_file = hub / "scripts" / "worker_mod.py"
    sc_file.write_text(
        '"""Worker.\n@domain_id: DOM-03\n"""\n\ndef work() -> str:\n    return "ok"\n',
        encoding="utf-8",
    )
    (hub / "nk_genome").mkdir(parents=True, exist_ok=True)
    return hub, sc_file


def _setup_bootstrap_ws(base: Path) -> Path:
    ws = base / "ws"
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    baseline = {
        "metrics": {
            "unit_tests_total": {"value": 1},
            "unit_tests_pass_pct": {"value": 100.0},
        }
    }
    (ws / "nk_tracking" / "quality_baseline.json").write_text(
        json.dumps(baseline), encoding="utf-8"
    )
    return ws


def _setup_registry_hub(base: Path) -> Path:
    hub = base / "hub"
    sk_dir = hub / ".agents" / "skills" / "NK-Builder-Skill"
    sk_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text(
        '---\nname: "NK-Builder-Skill"\nversion: "1.0.0-Generation"\n'
        'domain_id: "DOM-03"\ntools: [read_file]\nenable_mcp_tools: false\n---\n# Builder\n',
        encoding="utf-8",
    )
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "sample_tool.py").write_text(
        '"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 1\n',
        encoding="utf-8",
    )
    (hub / "nk_genome").mkdir(parents=True, exist_ok=True)
    return hub


def test_c032_onboarding_bypass_and_model_profile_fallback(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica C-032: trigger onboarding bypass e fallback NK_MODEL_PROFILE generation/carbon."""
    from _internal.nk_session_bootstrap.compaction_and_head import (
        _compute_fast_traffic_light,
    )

    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_boot_ws(tmp_path)

    monkeypatch.delenv("NK_MODEL_PROFILE", raising=False)
    res_gen = mod.run_bootstrap(
        workspace_root=ws, prompt="avvia ambiente nk", fast_stat=False, conversation_id="g3_c032_a"
    )
    assert res_gen["model_profile"] == "generation"
    assert res_gen["onboarding_bypass"] == "ONBOARDING_BYPASS_VERIFIED"
    assert res_gen["checks"]["meta_prompt_gate"]["mode"] == "BYPASSED"

    monkeypatch.setenv("NK_MODEL_PROFILE", "carbon")
    tp = tmp_path / "transcript.jsonl"
    tp.write_text(
        json.dumps({"type": "USER_INPUT", "content": "start nk generation"}) + "\n",
        encoding="utf-8",
    )
    res_carb = mod.run_bootstrap(
        workspace_root=ws, transcript_path=tp, fast_stat=False, conversation_id="g3_c032_b"
    )
    assert res_carb["model_profile"] == "carbon"
    assert res_carb["onboarding_bypass"] == "ONBOARDING_BYPASS_VERIFIED"
    assert res_carb["checks"]["meta_prompt_gate"]["enabled"] is False

    res_norm = mod.run_bootstrap(
        workspace_root=ws, prompt="analizza modulo target", fast_stat=False, conversation_id="g3_c032_c"
    )
    assert res_norm["onboarding_bypass"] == "NONE"
    assert res_norm["checks"]["meta_prompt_gate"]["mode"] == "CONFIRM"
    assert _compute_fast_traffic_light(100, 100000, profile="carbon")["status"] == "GREEN"
    assert _compute_fast_traffic_light(100, 100000, profile="standard")["status"] == "RED"


def test_c034_manifest_integrity_shards_and_rehydration(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-034a: integrita manifesto slim <=3150B, 7 shard, Single-SSOT agents e ratchet block."""
    from _internal.nk_registry_indexer import manifest_sync as ms

    mod = load_nk_script_module("nk_registry_indexer")
    hub, sc_file = _setup_manifest_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")

    sync_res = idx.sync(sync_staging=True)
    assert (sync_res["passed"], sync_res["sync_staging"], len(sync_res["shards_written"])) == (True, True, 7)

    rehydrated = idx.load_manifest()
    assert rehydrated is not None and "worker_mod.py" in rehydrated["scripts_index"]
    assert "NK-Builder-Agent" in rehydrated["native_agents_index"] and idx.verify()["passed"] is True

    mf_bytes = (hub / ".staging" / "nk_genome" / "nk_registry_manifest.json").stat().st_size
    dom00 = json.loads((hub / ".staging" / "nk_genome" / "shards" / "DOM-00.json").read_text(encoding="utf-8"))
    assert mf_bytes <= 3150
    assert dom00["global_hygiene_profile"] == {"portable": True}

    sc_file.unlink()
    ratchet_blk = idx.sync(sync_staging=True)
    assert ratchet_blk["passed"] is False and ratchet_blk["error_code"] == "ERR_REGISTRY_RATCHET_DOWN"
    assert idx.sync(sync_staging=True, allow_ratchet_down=True)["passed"] is True

    ssot_ag = hub / ".agents" / "plugins" / "nk-gate" / "agents" / "NK-Builder-Agent.md"
    ssot_ag.parent.mkdir(parents=True, exist_ok=True)
    ssot_ag.write_text('---\nname: "NK-Builder-Agent"\ndomain_id: "DOM-03"\ntools: [read_file]\n---\n# SSOT\n', encoding="utf-8")
    assert ms.sync_nk_gate_plugin_mirrors_impl(idx, False, hub / "nk_genome") == []
    assert idx.scan_native_agents()["NK-Builder-Agent"]["path"] == ".agents/plugins/nk-gate/agents/NK-Builder-Agent.md"


def test_c034_manifest_drift_detection_and_repair(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-034b: drift SHA-256/strutturale, preserve generated_at, tombstone e mirror nk-gate."""
    from _internal.nk_registry_indexer import manifest_sync as ms

    mod = load_nk_script_module("nk_registry_indexer")
    hub, sc_file = _setup_manifest_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")

    first_sync = idx.sync()
    ts1 = json.loads((hub / "nk_genome" / "nk_registry_manifest.json").read_text(encoding="utf-8"))["generated_at"]
    idx.sync()
    ts2 = json.loads((hub / "nk_genome" / "nk_registry_manifest.json").read_text(encoding="utf-8"))["generated_at"]
    assert first_sync["passed"] is True
    assert ts2 == ts1

    sc_file.write_text('"""Worker.\n@domain_id: DOM-03\n"""\n\ndef work() -> str:\n    return "drift_changed"\n', encoding="utf-8")
    drift_res = idx.verify()
    assert drift_res["passed"] is False
    assert drift_res["status"] == "DRIFT_DETECTED"
    assert any("Drift SHA-256" in msg for msg in drift_res["issues"])

    repair_res = idx.sync()
    repaired_ver = idx.verify()
    assert repair_res["passed"] is True
    assert repaired_ver["status"] == "VALID"

    (hub / ".staging").mkdir(parents=True, exist_ok=True)
    (hub / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/agents/NK-Builder-Agent/agent.md"]), encoding="utf-8")
    synced = ms.sync_nk_gate_plugin_mirrors_impl(idx, True, hub / "nk_genome")
    assert not any("NK-Builder-Agent" in p for p in synced)


def test_c037_resilient_polyglot_parse_and_cache_invalidation(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-037: parsing resiliente Python malformato, poliglotta e invalidazione cache."""
    from _internal.ast_repo_mapper.generator import RepoMapGenerator
    from _internal.ast_repo_mapper.models import RepoMapConfig
    from _internal.ast_repo_mapper.parser_resilient import ResilientParser

    broken_py = (
        "def healthy_fn(x: int) -> int:\n"
        "    return x + 1\n\n"
        "def partial_broken(a: int, b: str\n"
        "    invalid syntax here ???\n"
    )
    tree, warnings = ResilientParser.parse_safe(broken_py, filename="broken.py")
    assert tree is not None
    assert len(warnings) >= 1
    fn_names = [n.name for n in getattr(tree, "body", []) if hasattr(n, "name")]
    assert "healthy_fn" in fn_names
    assert "partial_broken" in fn_names

    ws = tmp_path / "poly"
    ws.mkdir()
    (ws / "app.py").write_text("def core_entry() -> int:\n    return 1\n", encoding="utf-8")
    view_tsx = ws / "view.tsx"
    view_tsx.write_text("export function WidgetPanel() { return 1; }\n", encoding="utf-8")
    (ws / "style.css").write_text(".panel-card { color: red; }\n", encoding="utf-8")

    cache_file = tmp_path / "map_cache.json"
    cfg = RepoMapConfig(max_tokens=1024, polyglot=True, cache_dir=str(cache_file))
    r1 = RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert r1.files_scanned == 3
    assert r1.cached_hits == 0
    assert "WidgetPanel" in r1.content

    r2 = RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert r2.cached_hits == r2.files_scanned

    view_tsx.write_text(
        "export function WidgetPanel() { return 1; }\n"
        "export function UpdatedBanner() { return 2; }\n",
        encoding="utf-8",
    )
    r3 = RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert r3.cached_hits < r3.files_scanned
    assert "UpdatedBanner" in r3.content


@pytest.mark.integration
def test_g3_rt_inspect_tail_chunked_backscan_and_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-038] Copre _inspect_tail_resilience_risks (vuoto, subagent, compaction, chunked) e _build_context_warning."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    assert rt._inspect_tail_resilience_risks(tmp_path / "missing.jsonl")["idle_gap_seconds"] == 0.0
    empty_f = tmp_path / "empty.jsonl"
    empty_f.write_bytes(b"")
    assert rt._inspect_tail_resilience_risks(empty_f)["effective_context_tokens"] == 0
    sub_f = tmp_path / "sub.jsonl"
    sub_f.write_text(json.dumps({"step_index": 0, "content": "<Agent System Instructions><subagent_reminder>"}) + "\n", encoding="utf-8")
    assert rt._inspect_tail_resilience_risks(sub_f)["kv_cache_cold_risk"] is False

    tr_comp = tmp_path / "tr_comp.jsonl"
    rows = [
        {"type": "PLANNER_RESPONSE", "created_at": "2026-01-01T00:00:00Z", "tool_calls": [{"name": "write_file"}] * 3},
        {"type": "CONTEXT_COMPACTION", "created_at": "2026-01-01T00:01:00Z"},
        {"type": "USER_INPUT", "created_at": "2026-01-01T00:02:00Z"},
        {"type": "USER_INPUT", "created_at": "2026-01-01T00:10:00Z", "input_tokens": 55000, "cache_read_tokens": 100},
    ]
    tr_comp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    res_c = rt._inspect_tail_resilience_risks(tr_comp, now_ts=1767226800.0)
    assert (res_c["rpc_stream_burst_risk"], res_c["kv_cache_cold_risk"], res_c["idle_gap_seconds"] >= 480.0) == (False, True, True)

    monkeypatch.setattr(rt, "BINARY_CHUNK_SIZE", 256)
    tr = tmp_path / "big.jsonl"
    lines = [json.dumps({"type": "USER_INPUT", "input_tokens": 12000, "cache_read_tokens": 1000})]
    lines.extend([json.dumps({"type": "USER_INPUT", "content": "step_row"})] * 14)
    tr.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = rt._inspect_tail_resilience_risks(tr, now_ts=time.time())
    tr_chunk = tmp_path / "chunk_cmp.jsonl"
    ch_lines = [json.dumps({"type": "USER_INPUT", "input_tokens": 9000, "cache_read_tokens": 0}), "{bad", "[1]", "plain"]
    ch_lines.extend([json.dumps({"type": "USER_INPUT", "content": "r"})] * 13)
    ch_lines.append(json.dumps({"type": "CONTEXT_COMPACTION", "created_at": "2026-01-01T00:05:00Z"}))
    tr_chunk.write_text("\n".join(ch_lines) + "\n", encoding="utf-8")
    res_cc = rt._inspect_tail_resilience_risks(tr_chunk, now_ts=time.time())
    rt_checks = [
        res["effective_context_tokens"],
        res_cc["effective_context_tokens"],
        "10 steps" in str(rt._build_context_warning("YELLOW", 10, 5000, {})),
        "14,000 tokens" in str(rt._build_context_warning("WARN", 10, 5000, {"effective_context_tokens": 14000})),
        "2,000 tokens" in str(rt._build_context_warning("WARN", 5, 2000, {})),
        "5,000 tokens" in str(rt._build_context_warning("RED", 10, 5000, {"effective_context_tokens": 0})),
        "RPC burst" in str(rt._build_context_warning("GREEN", 2, 100, {"rpc_stream_burst_risk": True})),
        rt._build_context_warning("GREEN", 2, 100, {}),
    ]
    assert rt_checks == [13000, 0, True, True, True, True, True, None]


@pytest.mark.integration
def test_g3_boot_cli_stdin_and_human_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-038] Copre nk_session_bootstrap _first_str_value, _read_hook_stdin_fields e report umano."""
    import io
    import sys
    mod = load_nk_script_module("nk_session_bootstrap")

    assert mod._first_str_value({"a": " ", "b": " ok "}, ("a", "b")) == "ok"
    assert mod._first_str_value({}, ("a",)) is None

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c_st", "transcript_path": "/t.jsonl", "prompt": "hi"})))
    assert mod._read_hook_stdin_fields(None, None, None) == ("c_st", "/t.jsonl", "hi")
    monkeypatch.setattr(sys, "stdin", io.StringIO("{bad"))
    assert mod._read_hook_stdin_fields("c1", None, None) == ("c1", None, None)
    monkeypatch.setattr(sys, "stdin", io.StringIO("[1,2]"))
    assert mod._read_hook_stdin_fields("c1", None, None) == ("c1", None, None)

    mod._print_bootstrap_human_report({
        "status": "PASS", "duration_ms": 4.2, "onboarding_bypass": "ONBOARDING_BYPASS_VERIFIED",
        "staging_dirty_warning": True, "issues": ["warn1"],
        "checks": {"project_isolation": {"passed": True, "details": "ok"}, "handoff_verify": {"status": "HANDOFF_VERIFY_OK", "provenance": "V2", "cache_mode": "FAST"}},
    })
    out = capsys.readouterr().out
    assert "[BOOTSTRAP: PASS" in out and "[HANDOFF_VERIFY: HANDOFF_VERIFY_OK" in out and "warn1" in out


@pytest.mark.integration
def test_g3_boot_main_cli_json_and_human_modes(
    tmp_path: Path, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-039] Copre nk_session_bootstrap.main, fast-pass WAL/handoff drift/pass e transcript_prompt."""
    import os
    from _internal.nk_session_bootstrap import bootstrap_checks as bc, transcript_prompt as tp

    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_bootstrap_ws(tmp_path)

    rc_j, out_j, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--force-full", "--json", "--conversation-id", "cid_cli1"])
    assert rc_j == 0
    assert json.loads(out_j)["status"] == "PASS"

    rc_h, out_h, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--conversation-id", "cid_cli2"])
    assert rc_h == 0
    assert "[BOOTSTRAP: PASS" in out_h
    assert "run_bootstrap" in mod.__dir__()
    assert mod.get_canonical_repo_batch_mutex_name(ws).startswith("Global\\")

    boot = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="cid_cli1")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_META_PROMPT_GATE_MODE", "INVALID_MODE")
        boot.run_bootstrap(fast_stat=True, prompt="esegui task reale")
        stale_wal = ws / ".wal" / "stale_fast.wal"
        stale_wal.parent.mkdir(parents=True, exist_ok=True)
        stale_wal.write_text('{"state": "PENDING"}', encoding="utf-8")
        os.utime(stale_wal, (1000.0, 1000.0))
        rep_fast = boot.run_bootstrap(fast_stat=True, handoff_verify=True, handoff_file=ws / "missing_hv.md")
    assert rep_fast["status"] == "FAIL"
    assert rep_fast["checks"]["wal_hygiene"]["stale_wals_purged"] >= 1

    rep_drift = {"checks": {}, "issues": [], "status": "PASS"}
    hv_drift = type("B", (), {"hub_root": ws, "project_root": ws, "workspace_root": ws, "explicit_prompt": "avvia", "conversation_id": "c1", "_resolve_bound_transcript_path": lambda self: None})()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("_internal.nk_session_bootstrap.handoff_verify.verify_handoff_envelope_live", lambda **_k: {"passed": True, "status": "HANDOFF_DRIFT_DETECTED", "drift_reasons": ["PN_SHA"]})
        bc._attach_handoff_verify_check(hv_drift, rep_drift)
    assert "Handoff live drift detected: PN_SHA" in rep_drift["issues"]

    ln_list = json.dumps({"role": "user", "content": ["parte1", {"text": "parte2"}]}).encode("utf-8")
    ln_sum = json.dumps({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}).encode("utf-8")
    ws_bad = tmp_path / "ws_bad_bc"
    ws_bad.mkdir()
    (ws_bad / "orphan.tmp").write_text("x", encoding="utf-8")
    b_bad = mod.NKSessionBootstrap(workspace_root=ws_bad, conversation_id="cid_bad")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(b_bad, "_verify_context_sentry", lambda **_k: {"status": "WARN", "warning": "CTX_WARN", "transcript_size": 99, "step_count": 2})
        rep_bad = b_bad.run_bootstrap(fast_stat=False)
        mp.setattr(boot, "_verify_context_sentry", lambda **_k: {"status": "WARN", "warning": "FAST_WARN", "transcript_size": 120, "step_count": 5})
        rep_fw = boot.run_bootstrap(fast_stat=True, handoff_verify=True, handoff_file=ws / "missing_hv2.md")
    bc_checks = [tp.extract_user_prompt_from_line(ln_list), tp.extract_user_prompt_from_line(ln_sum), rep_bad["status"], "CTX_WARN" in rep_bad["issues"], "FAST_WARN" in rep_fw["issues"]]
    assert bc_checks == ["parte1\nparte2", None, "FAIL", True, True]


@pytest.mark.integration
def test_g3_me_metadata_extract_scripts_and_agents(tmp_path: Path) -> None:
    """[C-033] Copre metadata_extract: extract_script_metadata_impl e parse_native_agent_metadata_impl."""
    from _internal.nk_registry_indexer import metadata_extract as me

    sc_dir = tmp_path / "scripts"
    (sc_dir / "_internal" / "my_tool").mkdir(parents=True)
    (sc_dir / "_internal" / "my_tool" / "cli.py").write_text('OPT = "--from-internal"\n', encoding="utf-8")
    tool = sc_dir / "my_tool.py"
    tool.write_text('"""Modulo: my_tool.py\n@domain_id: DOM-02\nDescrizione reale.\n"""\ndef build(p) -> None:\n    p.add_argument("--direct-flag")\n', encoding="utf-8")
    m_cache: dict[tuple[str, int, int], dict[str, object]] = {}
    meta1 = me.extract_script_metadata_impl(tool, meta_cache=m_cache)
    assert (meta1["domain_id"], meta1["cli_flags"]) == ("DOM-02", ["--direct-flag"])

    tool_fb = sc_dir / "my_fb.py"
    (sc_dir / "_internal" / "my_fb").mkdir(parents=True)
    (sc_dir / "_internal" / "my_fb" / "sub.py").write_text('FLAG = "--sub-flag"\n', encoding="utf-8")
    tool_fb.write_text('__nk_domain__ = "DOM-04"\n# ' + ("x" * 280) + "\n", encoding="utf-8")
    meta_fb = me.extract_script_metadata_impl(tool_fb, meta_cache=m_cache)
    assert meta_fb["domain_id"] == "DOM-04" and "--sub-flag" in meta_fb["cli_flags"]
    assert me.extract_script_metadata_impl(tool_fb, meta_cache=m_cache) is meta_fb

    stg_sc = tmp_path / ".staging" / "scripts"
    (tmp_path / "scripts" / "_internal" / "stg_m").mkdir(parents=True, exist_ok=True)
    (tmp_path / "scripts" / "_internal" / "stg_m" / "bad_sub.py").write_text("def oops(:\n", encoding="utf-8")
    (stg_sc / "_internal" / "stg_m").mkdir(parents=True, exist_ok=True)
    (stg_sc / "_internal" / "stg_m" / "ok.py").write_text('OPT = "--stg-opt"\n', encoding="utf-8")
    stg_m = stg_sc / "stg_m.py"
    stg_m.write_text('"""Modulo: stg_m.py\n@domain_id: DOM-01\n"""\nX = 1\n', encoding="utf-8")
    meta_stg = me.extract_script_metadata_impl(stg_m)

    m1 = me.parse_native_agent_metadata_impl("---\nname: NK-Test-Agent\ndomain_id: DOM-02\nenable_write_tools: true\ntools:\n  - read_file\n  - invoke_subagent\n---\nBody\n")
    m2 = me.parse_native_agent_metadata_impl("name: Plain\ntools: [\n  read_file, edit_file\n]\n")
    m3 = me.parse_native_agent_metadata_impl('---\nname: "NK-Builder-Agent"\ntools: [read_file, write_file, run_command]\nenable_mcp_tools: false\n---\n')
    m_unc = me.parse_native_agent_metadata_impl("name: Unc\ntools: [unclosed\n")
    m4 = me.parse_native_agent_metadata_impl(("pad\n" * 220) + "tools: [read_file]\n")
    me_checks = [m1["tools"], m1["enable_write_tools"], m1["enable_subagent_tools"], m_unc["tools"], m4["tools"], me._collect_internal_script_paths(tmp_path / "out.py"), "--stg-opt" in meta_stg["cli_flags"], "stg_m.py" in meta_stg["description"]]
    assert me_checks == [["read_file", "invoke_subagent"], True, True, [], [], [], True, True]
    assert (m2["tools"], m2["enable_write_tools"]) == (["read_file", "edit_file"], True)
    assert m3["enable_write_tools"] is True
    assert "run_command" in m3["tools"]


@pytest.mark.integration
def test_g3_me_collect_internal_integrity_index(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] Copre collect_internal_integrity_index e scripts_and_agents (tombstone, staging, agent.md)."""
    from _internal.nk_registry_indexer import metadata_extract as me, scripts_and_agents as sa

    ws = tmp_path / "int_ws"
    stg = ws / ".staging"
    (ws / "scripts" / "schemas").mkdir(parents=True)
    (ws / "scripts" / "schemas" / "c1.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "schemas" / "del.py").write_text("Y = 2\n", encoding="utf-8")
    (ws / "scripts" / "prod_del.py").write_text("Z = 3\n", encoding="utf-8")
    (stg / "scripts" / "schemas").mkdir(parents=True)
    (stg / "scripts" / "schemas" / "c1.py").write_text("X = 99\n", encoding="utf-8")
    (stg / ".agents" / "agents" / "NK-Builder-Agent").mkdir(parents=True)
    (stg / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md").write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file]\n---\n', encoding="utf-8")
    (ws / ".agents" / "agents" / "NK-Empty-Dir").mkdir(parents=True)
    (ws / ".agents" / "agents" / "NK-Del-Agent").mkdir(parents=True)
    (ws / ".agents" / "agents" / "NK-Del-Agent" / "agent.md").write_text("---\nname: Del\n---\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps(["scripts/prod_del.py", "scripts/schemas/del.py", ".agents/agents/NK-Del-Agent/agent.md"]), encoding="utf-8")
    (ws / "tests").mkdir()
    (ws / "tests" / "test_x.py").write_text("assert True\n", encoding="utf-8")
    idx_map = me.collect_internal_integrity_index(ws, stg, deleted_paths={"scripts/schemas/del.py"})
    assert "scripts/schemas/c1.py" in idx_map["files"]
    assert "scripts/schemas/del.py" not in idx_map["files"]

    mod = load_nk_script_module("nk_registry_indexer")
    idx = mod.NKRegistryIndexer(workspace_root=ws, global_config_dir=tmp_path / "gcfg")
    scs = sa.scan_scripts_impl(idx)
    ags = sa.scan_native_agents_impl(idx)
    assert "schemas/c1.py" in scs
    assert "prod_del.py" not in scs
    assert scs["schemas/c1.py"]["source_layer"] == "staging"
    assert "NK-Builder-Agent" in ags
    assert "NK-Empty-Dir" not in ags
    assert "NK-Del-Agent" not in ags


@pytest.mark.integration
def test_g3_ss_skills_scan_and_metadata(tmp_path: Path) -> None:
    """[C-033] Copre skills_scan: collect_priority_skills_impl e parse_skill_metadata_impl."""
    from _internal.nk_registry_indexer import skills_scan as ss

    hub = _setup_registry_hub(tmp_path)
    (hub / ".agents" / "skills" / "DelSkill").mkdir(parents=True)
    (hub / ".agents" / "skills" / "DelSkill" / "SKILL.md").write_text("# del\n", encoding="utf-8")
    (hub / ".agents" / "skills" / "EmptyDir").mkdir(parents=True)
    (hub / ".staging" / ".agents" / "skills" / "NK-Builder-Skill").mkdir(parents=True)
    (hub / ".staging" / ".agents" / "skills" / "NK-Builder-Skill" / "SKILL.md").write_text("# stg\n", encoding="utf-8")
    (hub / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/skills/DelSkill/SKILL.md"]), encoding="utf-8")

    mod = load_nk_script_module("nk_registry_indexer")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    assert ".agents/skills/DelSkill/SKILL.md" in ss.load_staging_deleted_paths_impl(idx)
    found = ss.collect_priority_skills_impl(idx)
    assert "NK-Builder-Skill" in found and ".staging" in str(found["NK-Builder-Skill"][0])
    assert "DelSkill" not in found and "EmptyDir" not in found

    content = (
        "---\nname: NK-Sample\nread_only: true\nrouting_keywords: [\"alpha\", \"beta\"]\n"
        "priority_keywords: [bad_json, gamma]\ncli_scripts: s1.py, s2.py\ntools:\n  - read_file\n  - run_command\n---\n"
        "<yaml_metadata_card>\nrole_identity: \"Tester\"\ndomain_id: \"DOM-04\"\nversion: \"1.0.0\"\nsector: \"AUDIT\"\nenable_mcp_tools: true\n</yaml_metadata_card>\n"
        "[Doc](references/guide.md) [Dup](references/guide.md) [Res](resources/t.json)\n"
    )
    meta = ss.parse_skill_metadata_impl(content)
    assert (meta["read_only"], meta["enable_mcp_tools"], meta["domain_id"]) == (True, True, "DOM-04")
    assert (meta["routing_keywords"], meta["priority_keywords"]) == (["alpha", "beta"], ["bad_json", "gamma"])
    assert (meta["cli_scripts"], meta["tools"], meta["auxiliary_links"]) == (["s1.py", "s2.py"], ["read_file", "run_command"], ["references/guide.md", "resources/t.json"])


@pytest.mark.integration
def test_g3_ss_resolve_skill_native_subagent_all_branches() -> None:
    """[C-039] Copre resolve_skill_native_subagent_impl per espliciti, nomi fissi e domini DOM-01..05."""
    from _internal.nk_registry_indexer import skills_scan as ss

    assert (
        ss.resolve_skill_native_subagent_impl("Any", "DOM-01", {"native_subagent": "Custom"}),
        ss.resolve_skill_native_subagent_impl("NK-Agent-Instruction-Forge", "DOM-03"),
        ss.resolve_skill_native_subagent_impl("NK-Delta-Architect", "DOM-03", {"domain_id": "DOM-03"}),
        ss.resolve_skill_native_subagent_impl("NK-Ideator", "DOM-02"),
        ss.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-04"),
        ss.resolve_skill_native_subagent_impl("X", "DOM-01"),
        ss.resolve_skill_native_subagent_impl("X", "DOM-05"),
        ss.resolve_skill_native_subagent_impl("X", "DOM-99"),
    ) == ("Custom", "NK-Builder-Agent", "NK-Builder-Agent", "NK-Arch-Specifier", "NK-RSI-Auditor", "Orchestrator-Direct", "NK-Scribe-Agent", "NK-Builder-Agent")


@pytest.mark.integration
def test_g3_gv_verify_manifest_structural_and_gate_drift(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-039] Copre governance_and_verify verify_impl su errori strutturali, conteggi e drift mirror nk-gate."""
    hub = _setup_registry_hub(tmp_path)
    (hub / ".agents" / "agents" / "NK-Builder-Agent").mkdir(parents=True)
    ag_md = hub / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md"
    ag_md.write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file]\n---\n', encoding="utf-8")
    mod = load_nk_script_module("nk_registry_indexer")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()

    mf_path = hub / "nk_genome" / "nk_registry_manifest.json"
    bad_mf = json.loads(mf_path.read_text(encoding="utf-8"))
    bad_mf.pop("shards", None)
    bad_mf.pop("global_hygiene_profile", None)
    bad_mf["domains"].pop("DOM-05", None)
    bad_mf["intent_dispatch_table"] = {"bad_entry": "not_dict", "bad_dom": {"domain_id": "DOM-99"}}
    bad_mf["skills_index"] = {}
    bad_mf["scripts_index"] = {}
    mf_path.write_text(json.dumps(bad_mf), encoding="utf-8")
    type(idx)._MANIFEST_CACHE.clear()
    res_struct = idx.verify()
    joined = "\n".join(res_struct["issues"])
    assert res_struct["passed"] is False
    assert "global_hygiene_profile" in joined
    assert "DOM-05" in joined
    assert "intent_dispatch_table" in joined
    assert "skill disallineati" in joined
    assert "script disallineati" in joined

    idx.sync()
    gate_dir = hub / ".agents" / "plugins" / "nk-gate"
    (gate_dir / "agents").mkdir(parents=True, exist_ok=True)
    (gate_dir / "agents" / "NK-Builder-Agent.md").unlink(missing_ok=True)
    (gate_dir / "plugin.json").write_text('{"name":"nk-gate"}', encoding="utf-8")
    ag_md.write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file, write_file]\n---\n', encoding="utf-8")
    res_gate = idx.verify()
    gate_joined = "\n".join(res_gate["issues"])
    assert res_gate["passed"] is False
    assert "Mirror nk-gate agents/NK-Builder-Agent.md mancante" in gate_joined
    assert "sub-agente nativo" in gate_joined


@pytest.mark.integration
def test_g3_gv_verify_clean_nk_gate_and_hash_cache(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-039] Copre verify_impl nk-gate Single-SSOT, governance_gt14 (EOL sha256 + RULE-01/CRIT-01/GT-14)."""
    from _internal.nk_registry_indexer import governance_gt14 as gt14

    hub = _setup_registry_hub(tmp_path)
    (hub / ".agents" / "agents" / "NK-Builder-Agent").mkdir(parents=True)
    ag_src = '---\nname: "NK-Builder-Agent"\ndomain_id: "DOM-03"\ntools: [read_file]\n---\n' + ("# pad\n" * 60)
    (hub / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md").write_text(ag_src, encoding="utf-8")
    (hub / "scripts" / "big_tool.py").write_text('"""Big.\n@domain_id: DOM-03\n"""\n' + ("X = 1\n" * 60), encoding="utf-8")
    gate_dir = hub / ".agents" / "plugins" / "nk-gate"
    (gate_dir / "agents").mkdir(parents=True, exist_ok=True)
    (gate_dir / "plugin.json").write_text('{"name":"nk-gate"}', encoding="utf-8")
    (gate_dir / "agents" / "NK-Builder-Agent.md").write_text(ag_src, encoding="utf-8")

    mod = load_nk_script_module("nk_registry_indexer")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()
    assert idx.verify()["passed"] is True

    (hub / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md").unlink()
    (hub / ".agents" / "agents" / "NK-Builder-Agent").rmdir()
    idx.sync()
    assert idx.verify()["passed"] is True
    assert idx.scan_native_agents()["NK-Builder-Agent"]["path"] == ".agents/plugins/nk-gate/agents/NK-Builder-Agent.md"

    (gate_dir / "agents" / "NK-Builder-Agent.md").write_text(ag_src + "\n# Drift\n", encoding="utf-8")
    res_dr = idx.verify()
    assert res_dr["passed"] is False and any("Drift SHA-256 rilevato sul sub-agente nativo: NK-Builder-Agent" in i for i in res_dr["issues"])

    crlf_f = tmp_path / "eol.txt"
    crlf_f.write_bytes(b"line1\r\nline2\r\n")
    import hashlib
    lf_sha = hashlib.sha256(b"line1\nline2\n").hexdigest()
    assert gt14.sha256_matches_eol_normalized_impl(crlf_f, "wrong", lf_sha) is True
    assert gt14.sha256_matches_eol_normalized_impl(tmp_path / "miss.txt", "a", "") is False

    bad_aud = hub / ".agents" / "agents" / "NK-RSI-Auditor" / "agent.md"
    bad_aud.parent.mkdir(parents=True)
    bad_aud.write_text('---\nname: NK-RSI-Auditor\nenable_subagent_tools: true\nenable_mcp_tools: true\ntools: [write_file, mcp_foo]\n---\n', encoding="utf-8")
    bad_spec = hub / ".agents" / "agents" / "NK-Specifier-Agent" / "agent.md"
    bad_spec.parent.mkdir(parents=True)
    bad_spec.write_text('---\nname: NK-Specifier-Agent\ntools: [run_command]\n---\n', encoding="utf-8")
    sk_bad = hub / ".agents" / "skills" / "Bad-Sk" / "SKILL.md"
    sk_bad.parent.mkdir(parents=True)
    sk_bad.write_text('---\nname: Bad-Sk\nenable_mcp_tools: true\ntools: [mcp_bar]\n---\n', encoding="utf-8")
    gt_issues = gt14.audit_gt14_crit01_entries_impl(idx, {"NK-RSI-Auditor": (bad_aud, bad_aud.stat()), "NK-Specifier-Agent": (bad_spec, bad_spec.stat())}, {"NK-Master-Hub": (sk_bad, sk_bad.stat()), "Bad-Sk": (sk_bad, sk_bad.stat())})
    joined_gt = "\n".join(gt_issues)
    gt_checks = ["RULE-01" in joined_gt, "CRIT-01" in joined_gt, "NK-Specifier-Agent" in joined_gt, "Bad-Sk" in joined_gt, gt14.verify_gt14_crit01_governance_impl(idx)["passed"]]
    assert gt_checks == [True, True, True, True, False]


@pytest.mark.integration
def test_g3_pc_atomic_cache_manager_roundtrip_and_errors(tmp_path: Path) -> None:
    """[C-035] Copre AtomicCacheManager e ast_repo_mapper.main (--symbol/--repo-map/--snapshot-out/--mode)."""
    from _internal.ast_repo_mapper.polyglot_and_cache import AtomicCacheManager

    cfile = tmp_path / "c.json"
    assert AtomicCacheManager.save_atomic({"version": "1", "files": {}}, cfile) is True
    assert AtomicCacheManager.load_safe(cfile)["version"] == "1"
    assert AtomicCacheManager.get_default_cache_path(tmp_path).name.startswith("repo_map_cache_")
    dir_path = tmp_path / "is_a_dir"
    dir_path.mkdir()
    assert AtomicCacheManager.save_atomic({"a": 1}, dir_path, max_retries=1) is False
    assert AtomicCacheManager.load_safe(tmp_path / "missing.json") is None
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    assert AtomicCacheManager.load_safe(bad_json, max_retries=1) is None

    ws = tmp_path / "arm_cli_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "cli_sym.py").write_text("def cli_target_fn() -> int:\n    return 9\n", encoding="utf-8")
    mapper = load_nk_script_module("ast_repo_mapper")
    snap = tmp_path / "snap" / "out.md"
    _, out_sym, _ = call_script_main_captured(mapper, ["--root", str(ws), "--symbol", "cli_target_fn"])
    _, out_json, _ = call_script_main_captured(mapper, ["--root", str(ws), "--repo-map", "--json", "--focus-files", "scripts/cli_sym.py", "--mode", "generation_mode_c"])
    _, out_snap, _ = call_script_main_captured(mapper, ["--root", str(ws), "--snapshot-out", str(snap)])
    assert json.loads(out_sym)["found"] is True
    assert "cli_target_fn" in json.loads(out_json)["content"]
    assert snap.is_file() and "[+] Snapshot saved" in out_snap


@pytest.mark.integration
def test_g3_sg_check_ssot_governance_rules_mismatches_and_root_bridge(tmp_path: Path) -> None:
    """[C-040] Copre check_ssot_governance: version mismatch, duplicati, rule orfane, root bridge e convergenza."""
    from types import SimpleNamespace
    from _internal.preflight_health_check import ssot_governance as sg
    from _internal.preflight_health_check.cleanup_and_wal import VERSION

    ws = tmp_path / "NK_Hub"
    (ws / ".agents" / "skills" / "S1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "S2").mkdir(parents=True)
    (ws / ".agents" / "agents" / "A1").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "agents" / "A1").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("# Generation\n## [RULE-01] A\n## [RULE-01] B\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S1" / "SKILL.md").write_text("version: 0.0.1\nRef [RULE-99] [RULE-XX]\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S2" / "SKILL.md").write_text("no version here\n", encoding="utf-8")
    (ws / ".staging" / ".agents" / "agents" / "A1" / "agent.md").write_text(f"Version {VERSION}\n", encoding="utf-8")
    (ws / ".agents" / "bin.dat").write_bytes(b"[RULE-88]")
    (ws / "nk_tracking").mkdir()
    (ws / "nk_tracking" / "quality_baseline.json").write_text("{bad", encoding="utf-8")
    (ws / "nk_genome").mkdir()
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")

    rb = tmp_path / ".agents" / "AGENTS.md"
    rb.parent.mkdir(parents=True)
    rb.write_text("outdated bridge\n", encoding="utf-8")

    chk = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    chk._resolve_overlay_file = lambda rel: sg.resolve_overlay_file(ws, rel)
    res_bad = sg.check_ssot_governance(chk)
    assert res_bad["passed"] is False and res_bad["duplicate_rule_ids"] == ["RULE-01"]
    assert "RULE-99" in res_bad["orphan_rule_refs"] and "RULE-88" not in res_bad["orphan_rule_refs"]
    assert len(res_bad["version_mismatches"]) >= 5
    assert res_bad["root_bridge_checked"] is True and res_bad["root_bridge_synced"] is False

    (ws / ".agents" / "skills" / "S2" / "SKILL.md").unlink()
    (ws / ".agents" / "skills" / "S2").rmdir()
    (ws / ".agents" / "AGENTS.md").write_text(f"# NK Hub Generation {VERSION}\n## [RULE-01] Ok\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S1" / "SKILL.md").write_text(f'---\nversion: "{VERSION}"\ndashboard_node: "1"\n---\n', encoding="utf-8")
    (ws / ".agents" / "agents" / "A1" / "agent.md").write_text(f'---\nversion: "{VERSION}"\n---\n', encoding="utf-8")
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": VERSION}), encoding="utf-8")
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"version": VERSION, "skills_index": {"S1": {"dashboard_node": "1"}}, "native_agents_index": {"A1": {}}}), encoding="utf-8")
    rb.write_text(f"{VERSION}\n1 skill\n1 sub-agenti\n1 nodi\n", encoding="utf-8")
    res_ok = sg.check_ssot_governance(chk)
    assert res_ok["passed"] is True and res_ok["root_bridge_synced"] is True
    assert sg.get_expected_skills_count(ws) == 1


@pytest.mark.integration
def test_g3_scaffolder_retrofit_legacy_genome_and_cli(tmp_path: Path) -> None:
    """Copre retrofit, legacy genome/, guardie ADS/Online e CLI main di external_project_scaffolder."""
    from _internal.external_project_scaffolder import scaffolder_cli

    proj = tmp_path / "AppRetro"
    (proj / "genome").mkdir(parents=True)
    (proj / "genome" / "implementation_plan.md").write_text("# Legacy Plan\n", encoding="utf-8")

    sc = scaffolder_cli.ExternalProjectScaffolder("AppRetro", proj, retrofit=True)
    res_ret = sc.retrofit(dry_run=False)
    assert res_ret["status"] == "SUCCESS"
    assert res_ret["mode"] == "retrofit"
    assert "# Legacy Plan" in (proj / "nk_genome" / "implementation_plan.md").read_text(encoding="utf-8")

    res_skip = sc.scaffold(retrofit=False, dry_run=False, force=False)
    assert res_skip["skipped_existing_count"] > 0
    res_force = sc.scaffold(retrofit=False, dry_run=False, force=True)
    assert res_force["created_files_count"] > 0

    with pytest.raises(ValueError, match="Alternate Data Stream"):
        scaffolder_cli.ExternalProjectScaffolder("BadADS", Path(f"{tmp_path}/sub:ads"))
    with pytest.raises(ValueError, match="NK_PROGET_ONLINE_READONLY"):
        scaffolder_cli.ExternalProjectScaffolder("BadOn", tmp_path / "NK Proget" / "Online" / "app")

    cli_dir = tmp_path / "CliDry"
    rc_ok, out_ok, _ = call_script_main_captured(
        scaffolder_cli, ["--name", "CliDry", "--target", str(cli_dir), "--dry-run", "--json"]
    )
    rc_bad, _, _ = call_script_main_captured(
        scaffolder_cli, ["--name", "Bad.", "--target", str(tmp_path / "bad_t")]
    )
    assert rc_ok == 0
    assert json.loads(out_ok)["status"] == "DRY_RUN"
    assert rc_bad == 1


@pytest.mark.integration
def test_g3_int_matrix_and_release_zip(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] Copre matrix_and_release.py (matrice, build_release_zip, excluded_prefixes e fallback bridge)."""
    import zipfile

    mod = load_nk_script_module("nk_registry_indexer")
    hub, _ = _setup_manifest_hub(tmp_path)
    (hub / "scripts" / "schemas").mkdir(parents=True)
    (hub / "scripts" / "schemas" / "c.py").write_text("X = 1\n", encoding="utf-8")
    (hub / "nk_docs_and_setup").mkdir()
    (hub / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text("# Bridge\n", encoding="utf-8")
    (hub / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (hub / "nk_tracking" / "reports_and_briefs" / "IB-20261129-ABCDEF.md").write_text("# Skip\n", encoding="utf-8")
    (hub / "FORENSIC_INSPECTOR_note.md").write_text("# Skip prefix\n", encoding="utf-8")
    (hub / "junk.tmp").write_text("x", encoding="utf-8")
    (hub / "junk.bak_1").write_text("x", encoding="utf-8")
    (hub / ".wal").mkdir()
    (hub / ".wal" / "x.wal").write_text("x", encoding="utf-8")

    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    mat = idx.generate_tas_certification_matrix()
    assert "# Matrice di Certificazione TAS" in mat
    assert "worker_mod.py" in mat
    assert "NK-Builder-Agent" in mat

    out_zip = hub / "out_rel.zip"
    zres = idx.build_release_zip(out_zip)
    assert zres["passed"] is True
    assert out_zip.is_file()
    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
    assert ".agents/AGENTS.md" in names
    assert "NK_Hub/scripts/worker_mod.py" in names
    assert "NK_Hub/junk.tmp" not in names
    assert "NK_Hub/FORENSIC_INSPECTOR_note.md" not in names

    (hub / "nk_docs_and_setup" / "root_bridge_AGENTS.md").unlink()
    zip2 = hub / "out_rel2.zip"
    assert idx.build_release_zip(zip2)["passed"] is True
    with zipfile.ZipFile(zip2, "r") as zf2:
        assert ".agents/skills.json" in zf2.namelist()


@pytest.mark.integration
def test_g3_int_registry_cli_main_all_actions(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] [C-034] Copre nk_registry_indexer.py main() su matrix, zip, global-filter, sync --verify, lookup e verify."""
    mod = load_nk_script_module("nk_registry_indexer")
    hub, sc_file = _setup_manifest_hub(tmp_path)
    gcfg = tmp_path / "gcfg"
    (gcfg / "skills" / "data-autocleaning").mkdir(parents=True)
    (gcfg / "skills" / "data-autocleaning" / "SKILL.md").write_text("# G\n", encoding="utf-8")

    rc_m, out_m, _ = call_script_main_captured(mod, ["--root", str(hub), "--generate-tas-matrix", "--json"])
    rc_mh, out_mh, _ = call_script_main_captured(mod, ["--root", str(hub), "--generate-tas-matrix"])
    zip_p = tmp_path / "cli_rel.zip"
    rc_z, out_z, _ = call_script_main_captured(mod, ["--root", str(hub), "--build-release-zip", str(zip_p), "--json"])
    rc_zh, _, _ = call_script_main_captured(mod, ["--root", str(hub), "--build-release-zip", str(tmp_path / "cli_rel_h.zip")])
    assert "tas_matrix_markdown" in json.loads(out_m)
    assert "NK-Builder-Skill" in out_mh
    assert json.loads(out_z)["passed"] is True

    rc_sv, out_sv, _ = call_script_main_captured(mod, ["--root", str(hub), "--sync", "--verify", "--json"])
    rc_svh, out_svh, _ = call_script_main_captured(mod, ["--root", str(hub), "--sync-staging", "--verify"])
    rc_afh, out_afh, _ = call_script_main_captured(mod, ["--root", str(hub), "--apply-global-filter"])
    rc_lh, _, _ = call_script_main_captured(mod, ["--root", str(hub), "--lookup", "DOM-03"])
    rc_lm, _, _ = call_script_main_captured(mod, ["--root", str(hub), "--lookup", "missing_kw_xyz"])
    rc_vh, out_vh, _ = call_script_main_captured(mod, ["--root", str(hub)])
    sc_file.unlink()
    rc_rf, out_rf, _ = call_script_main_captured(mod, ["--root", str(hub), "--apply-global-filter"])
    rc_vf, out_vf, _ = call_script_main_captured(mod, ["--root", str(hub)])
    from _internal.nk_registry_indexer import manifest_sync as ms
    idx_ms = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=gcfg)
    bad_jf = tmp_path / "bad_ms.json"
    bad_jf.write_text("{corrupt", encoding="utf-8")
    list_jf = tmp_path / "list_ms.json"
    list_jf.write_text("[1]", encoding="utf-8")
    ms._preserve_existing_generated_at(bad_jf, {"x": 1})
    ms._preserve_existing_generated_at(list_jf, {"x": 1})
    r_blk = idx_ms.sync(allow_ratchet_down=False)
    (hub / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")
    (hub / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")
    mod.NKRegistryIndexer._MANIFEST_CACHE.clear()
    ms_checks = [
        ms._strip_yaml_frontmatter("plain"),
        ms._strip_yaml_frontmatter("---\nunclosed"),
        ms.sync_nk_gate_plugin_mirrors_impl(idx_ms, False, tmp_path / "ext_g"),
        ms._collect_ratchet_prev_counts([tmp_path / "no_m.json", bad_jf]),
        r_blk["status"],
        idx_ms.load_manifest(),
    ]
    assert ms_checks == ["plain", "---\nunclosed", [], (0, 0), "RATCHET_BLOCKED", None]
    rc_list = [rc_m, rc_mh, rc_z, rc_zh, rc_sv, rc_svh, rc_afh, rc_lh, rc_lm, rc_vh, rc_rf, rc_vf]
    assert rc_list == [0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 1]
    assert json.loads(out_sv)["verify_status"] == "VALID"
    assert "[NK-REGISTRY-SYNC]" in out_svh
    assert "[NK-GLOBAL-FILTER]" in out_afh
    assert "ERR_REGISTRY_RATCHET_DOWN" in out_rf
    assert "[NK-REGISTRY-VERIFY]" in out_vh
    assert "DRIFT_DETECTED" in out_vf


@pytest.mark.integration
def test_g3_int_bootstrap_cli_and_transcript_discovery(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031] [C-032] Copre nk_session_bootstrap.main (--hook/--handoff-verify) e transcript_discovery."""
    import io
    import sys
    from _internal.nk_session_bootstrap import transcript_discovery as td

    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_bootstrap_ws(tmp_path)
    hf = tmp_path / "bad_handoff.md"
    hf.write_text("bad legacy", encoding="utf-8")
    hook_in = json.dumps({"conversationId": "c_hook", "prompt": "avvia nk"})
    rc_hk, out_hk, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--hook"], stdin_text=hook_in)
    rc_hv, out_hv, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--handoff-verify", "--handoff-file", str(hf), "--json"])
    assert (rc_hk, json.loads(out_hk)["onboarding_bypass"], rc_hv, json.loads(out_hv)["status"]) == (0, "ONBOARDING_BYPASS_VERIFIED", 1, "FAIL")

    assert (td._extract_cid_from_hook_name("probe_c1.jsonl"), td._extract_cid_from_hook_name("c2_integrity.json"), td._extract_cid_from_hook_name("fastguard_default.json")) == ("c1", "c2", "")
    hooks_d = isolated_nk_env / "nk_hooks_td"
    hooks_d.mkdir()
    monkeypatch.setattr(td, "get_hooks_temp_dir", lambda: hooks_d)
    (hooks_d / "probe_cid_only.jsonl").write_text("{}", encoding="utf-8")
    fake_cls = type("C", (), {"_get_hooks_temp_dir": staticmethod(lambda: hooks_d)})
    assert td.infer_active_conversation_id(fake_cls) == "cid_only"
    (hooks_d / "cid_two_integrity.json").write_text("{}", encoding="utf-8")
    assert td.infer_active_conversation_id(fake_cls) == ""

    brain = tmp_path / "brain"
    (brain / "c_sub" / ".system_generated" / "logs").mkdir(parents=True)
    (brain / "c_main" / ".system_generated" / "logs").mkdir(parents=True)
    sub_tp = brain / "c_sub" / ".system_generated" / "logs" / "transcript.jsonl"
    main_tp = brain / "c_main" / ".system_generated" / "logs" / "transcript.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<SYSTEM_MESSAGE> sender=parent"}) + "\n", encoding="utf-8")
    main_tp.write_text(json.dumps({"type": "USER_INPUT", "content": "ciao"}) + "\n", encoding="utf-8")
    boot_obj = mod.NKSessionBootstrap(workspace_root=ws)
    import os
    os.utime(sub_tp, (1000.0, 1000.0))
    os.utime(hooks_d / "probe_cid_only.jsonl", (100.0, 100.0))
    os.utime(hooks_d / "cid_two_integrity.json", (100.0, 100.0))
    recent_tp = td.find_recent_transcript(boot_obj, brain)
    (brain / "c_newer").mkdir()
    td_checks = [
        td._extract_cid_from_hook_name("fastguard_default_x.json"),
        td.infer_active_conversation_id(type("C0", (), {"_get_hooks_temp_dir": staticmethod(lambda: tmp_path / "no_hk")})),
        td.infer_active_conversation_id(fake_cls),
        td.find_recent_transcript(boot_obj, tmp_path / "no_brain"),
        recent_tp,
        td.has_newer_brain_directory(sub_tp),
        td.has_newer_brain_directory(tmp_path / "no_tp.jsonl"),
    ]
    assert td_checks == ["", "", "", None, main_tp, True, False]


@pytest.mark.integration
def test_g3_int_hv_v2_envelope_e2e_and_locale(tmp_path: Path) -> None:
    """[C-036] Copre handoff_verify: _build_allowed_repo_roots con Locale, _read_transcript_handoff, _resolve_session_start e verify_handoff_envelope_live."""
    from _internal.nk_common import epistemic_firewall_wire as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv

    hub = tmp_path / "NK_Hub"
    loc_app = tmp_path / "NK Proget" / "Locale" / "MyApp"
    (hub / "scripts").mkdir(parents=True)
    (loc_app / "scripts").mkdir(parents=True)
    (loc_app / "nk_tracking" / "anchor").mkdir(parents=True)
    roots = hv._build_allowed_repo_roots(hub.resolve(), loc_app.resolve())
    assert loc_app.resolve() in roots

    tp = tmp_path / "hv_tr.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "plain message"}) + "\n", encoding="utf-8")
    assert hv._read_transcript_handoff(tp, has_fb=True) is None
    assert hv._read_transcript_handoff(tp, has_fb=False) == "plain message"

    body = {
        "schema_version": "2.0.0", "handoff_id": "hv_loc", "conversation_id": "cid_s",
        "state_sha256": "0" * 64, "external_live_calls_prohibited": True,
        "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "ACTIVE_CONTINUATION"},
        "payload": {
            "handoff_mode": "ACTIVE_CONTINUATION", "failed_reasoning_included": False,
            "active_brief_id": "IB-20261129-ABCDEF", "requirements": [{"req_id": "R1", "text": "Verify"}],
            "ecosystem_repos": [{"repo_id": "MyApp", "repo_root": str(loc_app), "state_sha256": "0" * 64}],
            "transcript_raw_jsonl_included": False,
        },
    }
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    wire = f"{efw.HANDOFF_V2_START_ACTIVE}\n# [NK-HANDOFF-V2] Mode: ACTIVE_CONTINUATION\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_ACTIVE}"
    hf = tmp_path / "handoff_v2.md"
    hf.write_text(wire, encoding="utf-8")
    res = hv.verify_handoff_envelope_live(hub, loc_app, handoff_file=hf, receiver_cid="cid_r")
    assert (res["passed"], res["handoff_format"], "MyApp" in res["repos"]) == (True, "HANDOFF_V2", True)


@pytest.mark.integration
def test_g3_int_root_hygiene_and_wal_hygiene_edges(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-031] [C-037] Copre rami root_hygiene (TTL temp, hub/external, fast_cache hit, app/src dir) e wal_hygiene."""
    from _internal.nk_session_bootstrap import root_hygiene as rh
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    ws = _setup_bootstrap_ws(tmp_path)
    fresh_tmp = ws / "fresh.tmp"
    fresh_tmp.write_text("x", encoding="utf-8")
    (ws / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "src_app").mkdir()
    (ws / "src_app" / "m.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "app").mkdir()
    (ws / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")

    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0) == 0
    fresh_tmp.unlink()
    assert rh.has_root_file_pollution_quick(boot, is_hub_root=False) is False
    assert rh.has_root_file_pollution_quick(boot, is_hub_root=True) is True
    assert rh.get_root_mtime(boot) > 0.0

    boot._last_root_mtime = boot._get_root_mtime()
    boot.fast_cache_file.write_text(json.dumps({"workspace_root": str(ws), "timestamp_epoch": time.time(), "root_mtime": boot._last_root_mtime, "root_hygiene_violations": []}), encoding="utf-8")
    assert rh.check_root_hygiene(boot, use_fast_cache=True)["passed"] is True

    wal_dir = ws / ".wal"
    (wal_dir / "quarantine").mkdir(parents=True)
    (wal_dir / "quarantine" / "ignored.wal").write_text("x", encoding="utf-8")
    assert wh._dir_has_wal_entries(wal_dir) is False
    assert wh._dir_has_wal_entries(tmp_path / "missing_wal_dir") is False
    bad_w = wal_dir / "bad_q.wal"
    bad_w.write_text("{corrupt", encoding="utf-8")
    assert wh.quarantine_corrupted_wal(boot, bad_w) is not None


@pytest.mark.integration
def test_g3_int_fast_cache_and_resilience_tail_edges(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-031] [C-038] Copre fast_cache (disk newer, state_file fallback, delta window) e resilience_tail."""
    from _internal.nk_session_bootstrap import fast_cache as fc
    from _internal.nk_session_bootstrap import resilience_tail as rt

    ws = _setup_bootstrap_ws(tmp_path)
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="fc_cid", prompt="hello")
    res = boot.run_bootstrap(fast_stat=True)
    assert res["status"] == "PASS"

    boot._MEMORY_CACHE[boot._cache_mem_key]["timestamp_epoch"] = time.time() - 5.0
    assert fc.load_fast_cache(boot) is not None
    boot.fast_cache_file.write_text("[1, 2]", encoding="utf-8")
    boot._MEMORY_CACHE.pop(boot._cache_mem_key, None)
    assert fc.load_fast_cache(boot) is not None
    boot.state_file.write_text("{bad", encoding="utf-8")
    boot._MEMORY_CACHE.pop(boot._cache_mem_key, None)
    assert fc.load_fast_cache(boot) is None
    assert fc.is_cache_entry_valid(boot, {"workspace_root": "other_ws"}, "k_ws") is False

    tp = tmp_path / "fc_tr.jsonl"
    tp.write_text(json.dumps({"type": "MODEL_RESPONSE", "content": "ok"}) + "\n", encoding="utf-8")
    sz0 = tp.stat().st_size
    assert fc._verify_tp_delta_window(tp, None, {"last_transcript_size": sz0}, time.time(), 120.0, 65536) is True
    assert fc._verify_tp_delta_window(tmp_path / "no_tp.jsonl", None, {"last_transcript_size": 0}, time.time(), 120.0, 65536) is False
    assert fc._verify_tp_delta_window(tp, None, {"last_transcript_size": sz0}, time.time() + 999.0, 120.0, 65536) is False
    with open(tp, "ab") as bf:
        bf.write(b'{"type":"COMPACTION","compacted":true,"summary":"ok"}\n')
    assert fc._verify_tp_delta_window(tp, None, {"last_transcript_size": sz0}, time.time(), 120.0, 65536) is False
    sz1 = tp.stat().st_size
    with open(tp, "ab") as bf:
        bf.write(b'{"content":"avvia generation"}\n')
    assert fc._verify_tp_delta_window(tp, None, {"last_transcript_size": sz1}, time.time(), 120.0, 65536) is False
    assert fc.can_fast_pass(boot, cached={"timestamp_epoch": time.time(), "status": "FAIL"}) is False

    monkeypatch.setattr(rt, "BINARY_CHUNK_SIZE", 128)
    big_tr = tmp_path / "rt_big.jsonl"
    rows = [json.dumps({"type": "MODEL_RESPONSE", "input_tokens": 55000, "cache_read_tokens": 0, "tool_calls": [{"name": "write_file"}] * 3})]
    rows.extend([json.dumps({"type": "MODEL_RESPONSE", "content": "step"})] * 14)
    big_tr.write_text("\n".join(rows) + "\n", encoding="utf-8")
    rt_res = rt._inspect_tail_resilience_risks(big_tr, now_ts=time.time())
    assert rt_res["effective_context_tokens"] == 55000
    assert "Context warning" in str(rt._build_context_warning("YELLOW", 5, 1000, {}))


@pytest.mark.integration
def test_g3_int_metadata_extract_scripts_and_integrity(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] Copre metadata_extract, manifest_builder e cache_and_skills (legacy genome/corrupt cache)."""
    from _internal.nk_registry_indexer import cache_and_skills as cs, manifest_builder as mb, metadata_extract as me

    ws = tmp_path / "me_ws"
    lane_sc = ws / ".staging" / "lanes" / "L1" / "scripts"
    (lane_sc / "_internal" / "lane_tool").mkdir(parents=True)
    (ws / "scripts" / "_internal" / "lane_tool").mkdir(parents=True)
    (lane_sc / "_internal" / "lane_tool" / "opt.py").write_text('C = "--lane-const"\n', encoding="utf-8")
    (ws / "scripts" / "_internal" / "lane_tool" / "prod_only.py").write_text('P = "--prod-const"\n', encoding="utf-8")
    tool = lane_sc / "lane_tool.py"
    tool.write_text("# @domain_id: DOM-05\n# no add_argument here\nFLAG = '--top-const'\n", encoding="utf-8")
    meta = me.extract_script_metadata_impl(tool)
    assert meta["domain_id"] == "DOM-05" and {"--lane-const", "--prod-const", "--top-const"}.issubset(set(meta["cli_flags"]))

    broken = ws / "scripts" / "broken_tool.py"
    broken.write_text("def oops(:\n    pass\n", encoding="utf-8")
    assert me.extract_script_metadata_impl(broken)["classes"] == []

    hub, _ = _setup_manifest_hub(tmp_path)
    (hub / "nk_docs_and_setup").mkdir(exist_ok=True)
    (hub / "nk_docs_and_setup" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (hub / "nk_docs_and_setup" / "skip.zip").write_bytes(b"PK")
    (hub / ".staging" / "nk_docs_and_setup").mkdir(parents=True)
    (hub / ".staging" / "nk_docs_and_setup" / "guide.md").write_text("# Stage Guide\n", encoding="utf-8")
    reg_mod = load_nk_script_module("nk_registry_indexer")
    idx = reg_mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()
    docs_idx = mb.scan_docs_and_setup_impl(idx)
    assert "guide.md" in docs_idx and "skip.zip" not in docs_idx
    assert mb.resolve_library_path_impl(idx, "") is None
    assert mb.resolve_library_path_impl(idx, "guide.md") == "nk_docs_and_setup/guide.md"
    assert mb.resolve_library_path_impl(idx, "worker_mod") in ("scripts/worker_mod.py", None)
    assert mb.resolve_library_path_impl(idx, "no_such_file.md") is None

    leg = tmp_path / "leg_ws"
    (leg / "genome").mkdir(parents=True)
    (leg / "genome" / "concept_map.md").write_text("# Concept\n", encoding="utf-8")
    tet = cs.resolve_tetralogy_files_impl(idx, leg)
    assert tet["is_legacy_genome"] is True and "repo_map.md" in tet["missing_files"]
    cf = cs.get_persistent_cache_file_impl(reg_mod.NKRegistryIndexer, hub)
    cf.parent.mkdir(parents=True, exist_ok=True)
    cf.write_text("[1, 2]", encoding="utf-8")
    cs.load_persistent_hash_cache_impl(reg_mod.NKRegistryIndexer, hub)
    cs.save_persistent_hash_cache_impl(reg_mod.NKRegistryIndexer, hub)
    assert cf.is_file()


@pytest.mark.integration
def test_g3_int_governance_verify_and_shards_rehydrate(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-034] [C-039] Copre governance_and_verify (_verify_shards_budget, integrity, contracts) e shards_rehydrate."""
    from _internal.nk_registry_indexer import governance_and_verify as gv, shards_rehydrate as sr

    mod = load_nk_script_module("nk_registry_indexer")
    hub, _ = _setup_manifest_hub(tmp_path)
    (hub / "scripts" / "schemas").mkdir(parents=True)
    (hub / "scripts" / "_internal" / "demo").mkdir(parents=True)
    (hub / "scripts" / "_internal" / "demo" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (hub / "nk_tracking").mkdir(parents=True)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()
    (hub / "nk_tracking" / "internal_integrity_index.json").write_text(
        json.dumps({"files": {"scripts/_internal/demo/obs.py": {"kind": "internal", "sha256": "0" * 64}, "scripts/_internal/demo/a.py": {"kind": "internal", "sha256": "1" * 64}}}), encoding="utf-8"
    )
    (hub / "nk_genome" / "shards" / "DOM-00.json").unlink()
    (hub / "nk_genome" / "shards" / "DOM-01.json").write_text("{" + ("\"x\":1," * 1200) + "\"z\":1}", encoding="utf-8")
    ver = idx.verify()
    joined = "\n".join(ver["issues"])
    assert ver["passed"] is False
    assert "DOM-00.json mancante" in joined
    assert "supera il limite" in joined
    assert "mancanti da internal_integrity_index.json" in joined or "Drift SHA-256" in joined
    assert "nk_catalog_contracts.py mancante" in joined

    iss_bad: list[str] = []
    (hub / "nk_tracking" / "internal_integrity_index.json").write_text("{corrupt", encoding="utf-8")
    gv._verify_shards_budget(idx, {"genome_dir": str(tmp_path / "no_genome")}, iss_bad)
    assert gv._load_recorded_integrity_files(idx, iss_bad) is None
    (hub / "nk_tracking" / "internal_integrity_index.json").write_text("[]", encoding="utf-8")
    assert gv._load_recorded_integrity_files(idx, iss_bad) is None
    assert "internal_integrity_index.json illeggibile" in iss_bad[0]

    stg_mf = hub / ".staging" / "nk_genome" / "nk_registry_manifest.json"
    stg_mf.parent.mkdir(parents=True)
    (hub / "nk_genome" / "shards" / "DOM-06.json").write_text('{"release": "1.0"}', encoding="utf-8")
    (hub / "nk_genome" / "shards" / "DOM-02.json").write_text(json.dumps({
        "skills_index": {"S2": {"description": "d"}}, "scripts_index": {"x.py": {"loc": 1}},
        "native_agents_index": {"A2": {"domain_id": "DOM-02"}},
        "intent_dispatch_table": {"k_str": "mode_a", "k_dict": {"domain_id": "DOM-02", "primary_agent": "NK-Ideator"}},
    }), encoding="utf-8")
    rehy = sr.rehydrate_manifest_from_shards(stg_mf, {"domains": {"DOM-02": {"name": "ARCH"}}, "shards": {"DOM-06": "shards/DOM-06.json", "DOM-02": "shards/DOM-02.json", "MISS": "shards/NONE.json"}})
    assert rehy["release_meta"]["release"] == "1.0"
    assert "k_str" in rehy["intent_dispatch_table"]


@pytest.mark.integration
def test_g3_int_skills_scan_staging_and_facade_resolver(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] [C-036] Copre skills_scan, facade_resolver e hygiene_filter/hygiene_paths."""
    from _internal.ast_repo_mapper import facade_resolver as fr
    from _internal.nk_registry_indexer import hygiene_filter as hf, hygiene_paths as hp, skills_scan as ss

    empty_idx = type("I", (), {"workspace_root": tmp_path / "no1", "stage_dir": tmp_path / "no2", "_load_staging_deleted_paths": lambda self: {".agents/skills/DelSk/SKILL.md"}})()
    (tmp_path / "no1" / ".agents" / "skills" / "DelSk").mkdir(parents=True)
    (tmp_path / "no1" / ".agents" / "skills" / "DelSk" / "SKILL.md").write_text("---\nname: DelSk\n---\n", encoding="utf-8")
    (tmp_path / "no1" / ".agents" / "skills" / "NoMdSk").mkdir(parents=True)
    assert ss.collect_priority_skills_impl(empty_idx) == {}

    ws = tmp_path / "fr_ws"
    pkg = ws / "scripts" / "_internal" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("from .a import alpha\n", encoding="utf-8")
    (pkg / "a.py").write_text("from .b import beta\ndef alpha():\n    return 1\n", encoding="utf-8")
    (pkg / "b.py").write_text('_LAZY_EXPORT_MAP = {"beta": ("..pkg.c", "beta")}\nfrom .a import alpha\n', encoding="utf-8")
    (pkg / "c.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    (pkg / "bad_sub.py").write_text("def oops(:\n", encoding="utf-8")
    fac = ws / "scripts" / "fac.py"
    fac.write_text("from _internal.pkg import alpha, beta\nfrom _internal.pkg import alpha as a2\nfrom _internal.missing_x import z\nfrom _internal.pkg.bad_sub import nope\n", encoding="utf-8")
    nodes, _, _, _ = fr.extract_python_module_symbols(fac, "scripts/fac.py", fac.read_text(encoding="utf-8"), root_dir=ws)
    assert {"alpha", "beta"}.issubset({n.name for n in nodes})
    assert fr.are_internal_deps_fresh(None) is True
    assert fr.are_internal_deps_fresh("bad") is False
    assert fr._resolve_internal_file("os", []) is None
    assert fr._resolve_relative_module("_internal.pkg", "sub", 0, pkg / "__init__.py") == "sub"
    assert fr.is_file_stamp_valid(fac, "bad_int", 1, "a") is False  # type: ignore[arg-type]
    assert fr.is_file_stamp_valid(tmp_path / "no_stamp.py", 1, 1, "a") is False

    gcfg = tmp_path / "hy_gcfg"
    assert hp.apply_global_filter_impl(type("X", (), {"global_config_dir": gcfg / "missing", "workspace_root": ws})())["applied"] is False
    (gcfg / "plugins" / "p_dis").mkdir(parents=True)
    (gcfg / "plugins" / "p_dis" / "plugin.json").write_text('{"disabled": true}', encoding="utf-8")
    (gcfg / "config.json").write_text('["not-a-dict"]', encoding="utf-8")
    assert "p_dis" in hf._collect_disabled_plugins(gcfg, readonly_flag=True)
    q_res = hp._update_global_config_json(gcfg / "config.json", ("p_dis",))
    mod_ri = load_nk_script_module("nk_registry_indexer")
    gws = ws / ".gemini"
    idx_ws = mod_ri.NKRegistryIndexer(workspace_root=ws, global_config_dir=gws)
    (gws / "skills" / idx_ws.GCP_DATA_SKILLS[0]).mkdir(parents=True)
    (gws / "skills" / idx_ws.GCP_DATA_SKILLS[0] / "SKILL.md").write_text("---\nname: g\n---\n", encoding="utf-8")
    (gws / "plugins" / "science").mkdir(parents=True)
    (gws / "plugins" / "science" / "plugin.json").write_text('{"name":"science"}', encoding="utf-8")
    (gws / "config.json").write_text('["corrupt"]', encoding="utf-8")
    ws_flt = hp.apply_global_filter_impl(idx_ws)
    hp_checks = [q_res[0] and q_res[1] is not None, ws_flt["applied"], ws_flt["read_only"], ws_flt["moved_gcp_skills"] >= 1, ws_flt.get("config_corrupt", False)]
    assert hp_checks == [True, True, False, True, True]


@pytest.mark.integration
def test_g3_int_polyglot_cache_and_script_facade_attrs(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-033] [C-035] Copre __getattr__/__dir__, AtomicCacheManager e nk_registry_indexer.main CLI."""
    from _internal.ast_repo_mapper.polyglot_and_cache import AtomicCacheManager

    reg_mod = load_nk_script_module("nk_registry_indexer")
    boot_mod = load_nk_script_module("nk_session_bootstrap")

    assert "NKRegistryIndexer" in reg_mod.__dir__() and reg_mod.DOMAIN_TAXONOMY is not None
    with pytest.raises(AttributeError):
        _ = reg_mod.NON_EXISTENT_ATTR_G3
    assert boot_mod._parse_iso_epoch("2026-01-01T00:00:00Z") > 0
    with pytest.raises(AttributeError):
        _ = boot_mod.NON_EXISTENT_ATTR_G3

    nested_c = tmp_path / "nested" / "dir" / "cache.json"
    assert AtomicCacheManager.save_atomic({"k": "v"}, nested_c) is True
    assert AtomicCacheManager.load_safe(nested_c)["k"] == "v"

    hub, _ = _setup_manifest_hub(tmp_path)
    rc_f, out_f, _ = call_script_main_captured(reg_mod, ["--root", str(hub), "--apply-global-filter", "--json"])

    from _internal.ast_repo_mapper.models import SymbolGraph, SymbolNode, SymbolType
    from _internal.ast_repo_mapper.ranking_and_slicing import KarpathySurgicalSlicer
    import io, sys as _sys

    g = SymbolGraph()
    c_id, f_id, r_id, o_id, e_id, fn_id, k_id, m_id = "c1", "m_foc", "m_ret", "m_omit", "c_empty", "fn1", "const1", "m_unk"
    g.add_node(SymbolNode(id=c_id, name="Box", symbol_type=SymbolType.CLASS, module_path="m.py", line_start=1, line_end=10, signature="class Box:", docstring="CDoc"))
    g.add_node(SymbolNode(id=f_id, name="f", symbol_type=SymbolType.METHOD, parent_id=c_id, module_path="m.py", line_start=2, line_end=3, raw_source="def f(self): return 1"))
    g.add_node(SymbolNode(id=r_id, name="r", symbol_type=SymbolType.METHOD, parent_id=c_id, module_path="m.py", line_start=4, line_end=5, signature="def r(self):", docstring="RDoc"))
    g.add_node(SymbolNode(id=o_id, name="o", symbol_type=SymbolType.METHOD, parent_id=c_id, module_path="m.py", line_start=6, line_end=7))
    g.add_node(SymbolNode(id=e_id, name="Empty", symbol_type=SymbolType.CLASS, module_path="m.py", line_start=11, line_end=12))
    g.add_node(SymbolNode(id=fn_id, name="fn", symbol_type=SymbolType.FUNCTION, module_path="m.py", line_start=13, line_end=14, docstring="FDoc"))
    g.add_node(SymbolNode(id=k_id, name="K", symbol_type=SymbolType.CONSTANT, module_path="m.py", line_start=15, line_end=15, signature="K = 1"))
    g.add_node(SymbolNode(id=m_id, name="unk", symbol_type=SymbolType.METHOD, module_path="m.py", line_start=16, line_end=16))
    sl_out, sl_col, sl_om = KarpathySurgicalSlicer._render_slice_nodes([], g, {c_id, f_id}, {r_id, e_id, fn_id, k_id, m_id}, True)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_sys, "stdin", io.StringIO("{bad"))
        st_bad = boot_mod._read_hook_stdin_fields("c0", None, None)
        mp.setattr(_sys, "stdin", io.StringIO('["not-dict"]'))
        st_lst = boot_mod._read_hook_stdin_fields("c0", None, None)
        mp.setattr(_sys, "stdin", io.StringIO('{"lastUserInput": "avvia hub"}'))
        st_ok = boot_mod._read_hook_stdin_fields(None, None, None)
    boot_mod._print_bootstrap_human_report({"status": "PASS", "checks": {"handoff_verify": {"status": "PASS"}}, "staging_dirty_warning": True, "issues": ["i1"]})
    fin_checks = [rc_f, json.loads(out_f)["passed"], "RDoc" in sl_out, "FDoc" in sl_out, "K = 1" in sl_out, o_id in sl_om, r_id in sl_col, boot_mod._first_str_value({}, ("a",)), st_bad[0], st_lst[0], st_ok[2], boot_mod.verify_project_isolation(hub)["passed"], "passed" in boot_mod.enforce_wal_hygiene(hub), boot_mod.verify_fast_stat_invariant(hub, "c_iso")["passed"]]
    assert fin_checks == [0, True, True, True, True, True, True, None, "c0", "c0", "avvia hub", True, True, True]


@pytest.mark.integration
def test_g3_somega_m16_m17_and_single_ssot_agents(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[S-OMEGA] Copre M-16 root_bridge parity, M-17 manifest <=3150B e Single-SSOT 6 agenti plugins/nk-gate/agents."""
    from _internal.nk_common.constants import VERSION
    from _internal.preflight_health_check import ssot_governance as sg

    hub = _setup_registry_hub(tmp_path)
    ag_dir = hub / ".agents" / "plugins" / "nk-gate" / "agents"
    ag_dir.mkdir(parents=True)
    for idx_a in range(6):
        (ag_dir / f"NK-Agent-{idx_a}.md").write_text(f"---\nname: NK-Agent-{idx_a}\ntools: [read_file]\nenable_mcp_tools: false\n---\n", encoding="utf-8")
    (hub / "nk_docs_and_setup").mkdir()
    cnt = sg.get_catalog_counts(hub)
    doc_txt = f"Version `{VERSION}` | `{cnt['skills']}` `skill` | `{cnt['agents']}` `sub-agenti` | `{cnt['dashboard_nodes']}` `nodi`\n"
    (hub / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text(doc_txt, encoding="utf-8")
    rb_p = tmp_path / "root_AGENTS.md"
    rb_p.write_bytes(doc_txt.replace("\n", "\r\n").encode("utf-8"))

    chk = SimpleNamespace(workspace_root=hub, stage_dir=hub / ".staging", _resolve_overlay_file=lambda rel: sg.resolve_overlay_file(hub, rel))
    miss_ok: list[str] = []
    sg._check_root_bridge_parity(chk, rb_p, miss_ok)
    rb_p.write_text(doc_txt + "drift\n", encoding="utf-8")
    miss_bad: list[str] = []
    sg._check_root_bridge_parity(chk, rb_p, miss_bad)

    idx = load_nk_script_module("nk_registry_indexer").NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    sync_res = idx.sync()
    mf_p = hub / "nk_genome" / "nk_registry_manifest.json"
    mf_data = json.loads(mf_p.read_text(encoding="utf-8"))
    gt14 = idx.verify_gt14_crit01_governance()

    assert (miss_ok, "root_bridge_AGENTS.md_sha256_parity" in miss_bad) == ([], True)
    assert (sync_res["passed"], mf_p.stat().st_size <= 3150, mf_data["global_hygiene_profile"]) == (True, True, {})
    assert (gt14["passed"], gt14["agents_checked"]) == (True, 6)
