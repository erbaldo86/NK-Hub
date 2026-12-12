# -*- coding: utf-8 -*-
"""Test Grid G3 Integration consolidati: C-031..C-040, C-084, C-085, S-OMEGA."""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g3]


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _run_expect_error(fn: Any, *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
    except Exception as exc:
        return f"{type(exc).__name__}:{exc}"
    return ""


def _setup_bootstrap_ws(base: Path) -> Path:
    ws = base / "ws"
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    baseline = {"metrics": {"unit_tests_total": {"value": 1}, "unit_tests_pass_pct": {"value": 100.0}}}
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    return ws


def _setup_manifest_hub(base: Path) -> Tuple[Path, Path]:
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
    sc_file.write_text('"""Worker.\n@domain_id: DOM-03\n"""\n\ndef work() -> str:\n    return "ok"\n', encoding="utf-8")
    (hub / "nk_genome").mkdir(parents=True, exist_ok=True)
    return hub, sc_file


def _run_stdin_reads(mod: Any) -> Tuple[Any, Any, Any, Any]:
    orig_stdin = sys.stdin
    try:
        sys.stdin = io.StringIO(json.dumps({"conversationId": "c_st", "transcript_path": "/t.jsonl", "prompt": "hi"}))
        r_ok = mod._read_hook_stdin_fields(None, None, None)
        sys.stdin = io.StringIO("{bad")
        r_bad = mod._read_hook_stdin_fields("c1", None, None)
        sys.stdin = io.StringIO("[1,2]")
        r_lst = mod._read_hook_stdin_fields("c1", None, None)
        sys.stdin = io.StringIO('{"lastUserInput": "avvia hub"}')
        r_lui = mod._read_hook_stdin_fields(None, None, None)
    finally:
        sys.stdin = orig_stdin
    return r_ok, r_bad, r_lst, r_lui


def _run_bootstrap_fast_and_warn_probes(
    tmp_path: Path, ws: Path, mod: Any, bc: Any
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    from _internal.nk_session_bootstrap import handoff_verify as hv

    boot = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="cid_cli1")
    ws_bad = tmp_path / "ws_bad_bc"
    ws_bad.mkdir()
    (ws_bad / "orphan.tmp").write_text("x", encoding="utf-8")
    b_bad = mod.NKSessionBootstrap(workspace_root=ws_bad, conversation_id="cid_bad")
    rep_drift: Dict[str, Any] = {"checks": {}, "issues": [], "status": "PASS"}
    hv_drift = SimpleNamespace(hub_root=ws, project_root=ws, workspace_root=ws, explicit_prompt="avvia", conversation_id="c1", _resolve_bound_transcript_path=lambda: None)
    orig_gate = os.environ.get("NK_META_PROMPT_GATE_MODE")
    orig_hv = hv.verify_handoff_envelope_live
    try:
        os.environ["NK_META_PROMPT_GATE_MODE"] = "INVALID_MODE"
        boot.run_bootstrap(fast_stat=True, prompt="esegui task reale")
        stale_wal = ws / ".wal" / "stale_fast.wal"
        stale_wal.parent.mkdir(parents=True, exist_ok=True)
        stale_wal.write_text('{"state": "PENDING"}', encoding="utf-8")
        os.utime(stale_wal, (1000.0, 1000.0))
        rep_fast = boot.run_bootstrap(fast_stat=True, handoff_verify=True, handoff_file=ws / "missing_hv.md")
        hv.verify_handoff_envelope_live = lambda **_k: {"passed": True, "status": "HANDOFF_DRIFT_DETECTED", "drift_reasons": ["PN_SHA"]}
        bc._attach_handoff_verify_check(hv_drift, rep_drift)
        b_bad._verify_context_sentry = lambda **_k: {"status": "WARN", "warning": "CTX_WARN", "transcript_size": 99, "step_count": 2}
        rep_bad = b_bad.run_bootstrap(fast_stat=False)
        boot._verify_context_sentry = lambda **_k: {"status": "WARN", "warning": "FAST_WARN", "transcript_size": 120, "step_count": 5}
        rep_fw = boot.run_bootstrap(fast_stat=True, handoff_verify=True, handoff_file=ws / "missing_hv2.md")
    finally:
        hv.verify_handoff_envelope_live = orig_hv
        if orig_gate is None:
            os.environ.pop("NK_META_PROMPT_GATE_MODE", None)
        else:
            os.environ["NK_META_PROMPT_GATE_MODE"] = orig_gate
    return rep_fast, rep_drift, rep_bad, rep_fw


def _run_onboarding_and_transcript_discovery(
    tmp_path: Path, isolated_nk_env: Path, ws: Path, mod: Any, td: Any, rt: Any
) -> List[Any]:
    tp = tmp_path / "transcript.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "start nk generation"}) + "\n", encoding="utf-8")
    orig_prof = os.environ.get("NK_MODEL_PROFILE")
    try:
        os.environ.pop("NK_MODEL_PROFILE", None)
        res_gen = mod.run_bootstrap(workspace_root=ws, prompt="avvia ambiente nk", fast_stat=False, conversation_id="g3_c032_a")
        os.environ["NK_MODEL_PROFILE"] = "carbon"
        res_carb = mod.run_bootstrap(workspace_root=ws, transcript_path=tp, fast_stat=False, conversation_id="g3_c032_b")
    finally:
        if orig_prof is None:
            os.environ.pop("NK_MODEL_PROFILE", None)
        else:
            os.environ["NK_MODEL_PROFILE"] = orig_prof
    res_norm = mod.run_bootstrap(workspace_root=ws, prompt="analizza modulo target", fast_stat=False, conversation_id="g3_c032_c")
    hooks_d = isolated_nk_env / "nk_hooks_env"
    (hooks_d / "probe_cid_only.jsonl").write_text("{}", encoding="utf-8")
    fake_cls = SimpleNamespace(_get_hooks_temp_dir=lambda: hooks_d)
    cid_one = td.infer_active_conversation_id(fake_cls)
    (hooks_d / "cid_two_integrity.json").write_text("{}", encoding="utf-8")
    os.utime(hooks_d / "probe_cid_only.jsonl", (100.0, 100.0))
    os.utime(hooks_d / "cid_two_integrity.json", (100.0, 100.0))
    brain = tmp_path / "brain"
    (brain / "c_sub" / ".system_generated" / "logs").mkdir(parents=True)
    (brain / "c_main" / ".system_generated" / "logs").mkdir(parents=True)
    sub_tp, main_tp = brain / "c_sub" / ".system_generated" / "logs" / "transcript.jsonl", brain / "c_main" / ".system_generated" / "logs" / "transcript.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<SYSTEM_MESSAGE> sender=parent"}) + "\n", encoding="utf-8")
    main_tp.write_text(json.dumps({"type": "USER_INPUT", "content": "ciao"}) + "\n", encoding="utf-8")
    os.utime(sub_tp, (1000.0, 1000.0))
    recent_tp = rt.find_recent_transcript(mod.NKSessionBootstrap(workspace_root=ws), brain)
    (brain / "c_newer").mkdir()
    return [
        res_gen["model_profile"], res_gen["onboarding_bypass"], res_gen["checks"]["meta_prompt_gate"]["mode"],
        res_carb["model_profile"], res_carb["checks"]["meta_prompt_gate"]["enabled"],
        res_norm["onboarding_bypass"], res_norm["checks"]["meta_prompt_gate"]["mode"],
        td._compute_fast_traffic_light(100, 100000, profile="carbon")["status"],
        td._compute_fast_traffic_light(100, 100000, profile="standard")["status"],
        td._extract_cid_from_hook_name("probe_c1.jsonl"), td._extract_cid_from_hook_name("fastguard_default.json"),
        cid_one, td.infer_active_conversation_id(fake_cls), recent_tp == main_tp,
        rt.has_newer_brain_directory(sub_tp), rt.has_newer_brain_directory(tmp_path / "no_tp.jsonl"),
    ]


def test_g3_int_bootstrap_onboarding_cli_and_transcript_discovery(
    tmp_path: Path, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-031][C-032][C-038][C-039] Copre onboarding bypass, model_profile, CLI hook/json/human, stdin e transcript discovery."""
    from _internal.nk_session_bootstrap import bootstrap as bc, constants as td, resilience_tail as rt

    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_bootstrap_ws(tmp_path)
    onb_res = _run_onboarding_and_transcript_discovery(tmp_path, isolated_nk_env, ws, mod, td, rt)

    stdin_res = _run_stdin_reads(mod)
    capsys.readouterr()
    mod._print_bootstrap_human_report({"status": "PASS", "duration_ms": 4.2, "onboarding_bypass": "ONBOARDING_BYPASS_VERIFIED", "staging_dirty_warning": True, "issues": ["warn1"], "checks": {"project_isolation": {"passed": True, "details": "ok"}, "handoff_verify": {"status": "HANDOFF_VERIFY_OK", "provenance": "V2", "cache_mode": "FAST"}}})
    human_out = capsys.readouterr().out
    rc_j, out_j, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--force-full", "--json", "--conversation-id", "cid_cli1"])
    rc_h, out_h, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--conversation-id", "cid_cli2"])
    hf = tmp_path / "bad_handoff.md"
    hf.write_text("bad legacy", encoding="utf-8")
    rc_hk, out_hk, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--hook"], stdin_text=json.dumps({"conversationId": "c_hook", "prompt": "avvia nk"}))
    rc_hv, out_hv, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--handoff-verify", "--handoff-file", str(hf), "--json"])
    rep_fast, rep_drift, rep_bad, rep_fw = _run_bootstrap_fast_and_warn_probes(tmp_path, ws, mod, bc)

    got_cli = [
        mod._first_str_value({"a": " ", "b": " ok "}, ("a", "b")), mod._first_str_value({}, ("a",)),
        stdin_res, "[BOOTSTRAP: PASS" in human_out, "[HANDOFF_VERIFY: HANDOFF_VERIFY_OK" in human_out,
        rc_j, json.loads(out_j)["status"], rc_h, "[BOOTSTRAP: PASS" in out_h,
        rc_hk, json.loads(out_hk)["onboarding_bypass"], rc_hv, json.loads(out_hv)["status"],
        rep_fast["status"], rep_fast["checks"]["wal_hygiene"]["stale_wals_purged"] >= 1,
        "Handoff live drift detected: PN_SHA" in rep_drift["issues"], rep_bad["status"],
        "CTX_WARN" in rep_bad["issues"], "FAST_WARN" in rep_fw["issues"],
        td.extract_user_prompt_from_line(json.dumps({"role": "user", "content": ["p1", {"text": "p2"}]}).encode("utf-8")),
        td.extract_user_prompt_from_line(json.dumps({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}).encode("utf-8")),
    ]
    assert onb_res == ["generation", "ONBOARDING_BYPASS_VERIFIED", "BYPASSED", "carbon", False, "NONE", "CONFIRM", "GREEN", "RED", "c1", "", "cid_only", "", True, True, False]
    assert got_cli == ["ok", None, (("c_st", "/t.jsonl", "hi"), ("c1", None, None), ("c1", None, None), (None, None, "avvia hub")), True, True, 0, "PASS", 0, True, 0, "ONBOARDING_BYPASS_VERIFIED", 1, "FAIL", "FAIL", True, True, "FAIL", True, True, "p1\np2", None]


def _run_append_bytes(path: Path, payload: bytes) -> None:
    with open(path, "ab") as bf:
        bf.write(payload)


def _run_int_bootstrap_hygiene_and_cache(tmp_path: Path, mod: Any, boot_pkg: Any, wh: Any) -> List[Any]:
    ws = _setup_bootstrap_ws(tmp_path)
    fresh_tmp = ws / "fresh.tmp"
    fresh_tmp.write_text("x", encoding="utf-8")
    (ws / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "src_app").mkdir()
    (ws / "src_app" / "m.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "app").mkdir()
    (ws / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")
    boot_rh = mod.NKSessionBootstrap(workspace_root=ws)
    clean_fresh = boot_pkg.cleanup_orphan_root_temp_files(boot_rh, ttl_seconds=60.0)
    fresh_tmp.unlink()
    poll_ext, poll_hub = boot_pkg.has_root_file_pollution_quick(boot_rh, is_hub_root=False), boot_pkg.has_root_file_pollution_quick(boot_rh, is_hub_root=True)
    boot_rh._last_root_mtime = boot_rh._get_root_mtime()
    boot_rh.fast_cache_file.write_text(json.dumps({"workspace_root": str(ws), "timestamp_epoch": time.time(), "root_mtime": boot_rh._last_root_mtime, "root_hygiene_violations": []}), encoding="utf-8")
    rh_ok = boot_pkg.check_root_hygiene(boot_rh, use_fast_cache=True)["passed"]

    wal_dir = ws / ".wal"
    (wal_dir / "quarantine").mkdir(parents=True)
    (wal_dir / "quarantine" / "ignored.wal").write_text("x", encoding="utf-8")
    dir_empty, dir_miss = wh._dir_has_wal_entries(wal_dir), wh._dir_has_wal_entries(tmp_path / "missing_wal_dir")
    bad_w = wal_dir / "bad_q.wal"
    bad_w.write_text("{corrupt", encoding="utf-8")
    q_res = wh.quarantine_corrupted_wal(boot_rh, bad_w)

    boot = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="fc_cid", prompt="hello")
    res_fc = boot.run_bootstrap(fast_stat=True)
    boot._MEMORY_CACHE[boot._cache_mem_key]["timestamp_epoch"] = time.time() - 5.0
    fc_mem = boot_pkg.load_fast_cache(boot) is not None
    boot.fast_cache_file.write_text("[1, 2]", encoding="utf-8")
    boot._MEMORY_CACHE.pop(boot._cache_mem_key, None)
    fc_state = boot_pkg.load_fast_cache(boot) is not None
    boot.state_file.write_text("{bad", encoding="utf-8")
    boot._MEMORY_CACHE.pop(boot._cache_mem_key, None)
    fc_none = boot_pkg.load_fast_cache(boot) is None

    tp = tmp_path / "fc_tr.jsonl"
    tp.write_text(json.dumps({"type": "MODEL_RESPONSE", "content": "ok"}) + "\n", encoding="utf-8")
    sz0 = tp.stat().st_size
    d_ok = boot_pkg._verify_tp_delta_window(tp, None, {"last_transcript_size": sz0}, time.time(), 120.0, 65536)
    _run_append_bytes(tp, b'{"type":"COMPACTION","compacted":true,"summary":"ok"}\n')
    d_cmp = boot_pkg._verify_tp_delta_window(tp, None, {"last_transcript_size": sz0}, time.time(), 120.0, 65536)
    sz1 = tp.stat().st_size
    _run_append_bytes(tp, b'{"content":"avvia generation"}\n')
    d_kw = boot_pkg._verify_tp_delta_window(tp, None, {"last_transcript_size": sz1}, time.time(), 120.0, 65536)
    return [clean_fresh, poll_ext, poll_hub, rh_ok, dir_empty, dir_miss, q_res is not None, res_fc["status"], fc_mem, fc_state, fc_none, boot_pkg.is_cache_entry_valid(boot, {"workspace_root": "other_ws"}, "k_ws"), d_ok, d_cmp, d_kw, boot_pkg.can_fast_pass(boot, cached={"timestamp_epoch": time.time(), "status": "FAIL"})]


def test_g3_int_bootstrap_hygiene_wal_fast_cache_and_resilience_tail(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-036][C-037][C-038] Copre root/wal hygiene, fast_cache, resilience_tail >64KB e handoff V2 locale."""
    import _internal.nk_session_bootstrap as boot_pkg
    from _internal.nk_common import epistemic_firewall_rules as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv, resilience_tail as rt, wal_hygiene as wh

    mod = load_nk_script_module("nk_session_bootstrap")
    hyg_res = _run_int_bootstrap_hygiene_and_cache(tmp_path, mod, boot_pkg, wh)

    big_tr = tmp_path / "big_64k.jsonl"
    big_rows = [json.dumps({"type": "USER_INPUT", "input_tokens": 12000, "cache_read_tokens": 1000})]
    big_rows.extend([json.dumps({"type": "USER_INPUT", "content": "r" * 80})] * 1100)
    big_tr.write_text("\n".join(big_rows) + "\n", encoding="utf-8")
    tr_comp = tmp_path / "tr_comp.jsonl"
    tr_comp.write_text("\n".join(json.dumps(r) for r in ({"type": "CONTEXT_COMPACTION", "created_at": "2026-01-01T00:01:00Z"}, {"type": "USER_INPUT", "created_at": "2026-01-01T00:10:00Z", "input_tokens": 55000, "cache_read_tokens": 100})) + "\n", encoding="utf-8")

    hub_l, loc_app = tmp_path / "NK_Hub", tmp_path / "NK Proget" / "Locale" / "MyApp"
    (hub_l / "scripts").mkdir(parents=True)
    (loc_app / "scripts").mkdir(parents=True)
    (loc_app / "nk_tracking" / "anchor").mkdir(parents=True)
    body = {"schema_version": "2.0.0", "handoff_id": "hv_loc", "conversation_id": "cid_s", "state_sha256": "0" * 64, "external_live_calls_prohibited": True, "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "ACTIVE_CONTINUATION"}, "payload": {"handoff_mode": "ACTIVE_CONTINUATION", "failed_reasoning_included": False, "active_brief_id": "IB-20261129-ABCDEF", "requirements": [{"req_id": "R1", "text": "Verify"}], "ecosystem_repos": [{"repo_id": "MyApp", "repo_root": str(loc_app), "state_sha256": "0" * 64}], "transcript_raw_jsonl_included": False}}
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    hf = tmp_path / "handoff_v2.md"
    hf.write_text(f"{efw.HANDOFF_V2_START_ACTIVE}\n# [NK-HANDOFF-V2] Mode: ACTIVE_CONTINUATION\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_ACTIVE}", encoding="utf-8")
    res_hv = hv.verify_handoff_envelope_live(hub_l, loc_app, handoff_file=hf, receiver_cid="cid_r")

    got_tail = [
        rt._inspect_tail_resilience_risks(tmp_path / "miss.jsonl")["idle_gap_seconds"],
        rt._inspect_tail_resilience_risks(tr_comp, now_ts=1767226800.0)["kv_cache_cold_risk"],
        rt._inspect_tail_resilience_risks(big_tr, now_ts=time.time())["effective_context_tokens"],
        "14,000 tokens" in str(rt._build_context_warning("WARN", 10, 5000, {"effective_context_tokens": 14000})),
        "RPC burst" in str(rt._build_context_warning("GREEN", 2, 100, {"rpc_stream_burst_risk": True})),
        rt._build_context_warning("GREEN", 2, 100, {}),
        loc_app.resolve() in hv._build_allowed_repo_roots(hub_l.resolve(), loc_app.resolve()),
        res_hv["passed"], res_hv["handoff_format"], "MyApp" in res_hv["repos"],
    ]
    assert hyg_res == [0, False, True, True, False, False, True, "PASS", True, True, True, False, True, False, False, False]
    assert got_tail == [0.0, True, 13000, True, True, None, True, True, "HANDOFF_V2", True]


def test_g3_int_registry_manifest_shards_drift_and_cli(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033][C-034][C-085] Copre sync/staging 7 shard, <=3150B, drift SHA-256, tombstone, ratchet e CLI main."""
    mod = load_nk_script_module("nk_session_handoff")
    hub, sc_file = _setup_manifest_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")

    sync_res = idx.sync(sync_staging=True)
    rehydrated = idx.load_manifest()
    mf_bytes = (hub / ".staging" / "nk_genome" / "nk_registry_manifest.json").stat().st_size
    dom00 = _read_json(hub / ".staging" / "nk_genome" / "shards" / "DOM-00.json")

    hub_d, sc_d = _setup_manifest_hub(tmp_path / "drift")
    idx_d = mod.NKRegistryIndexer(workspace_root=hub_d, global_config_dir=tmp_path / "gcfg_d")
    idx_d.sync()
    ts1 = _read_json(hub_d / "nk_genome" / "nk_registry_manifest.json")["generated_at"]
    sc_d.write_text('"""Worker.\n@domain_id: DOM-03\n"""\n\ndef work() -> str:\n    return "drift_changed"\n', encoding="utf-8")
    drift_res = idx_d.verify()
    repair_res, repaired_ver = idx_d.sync(), idx_d.verify()

    sc_file.unlink()
    ratchet_blk = idx.sync(sync_staging=True)
    ratchet_ok = idx.sync(sync_staging=True, allow_ratchet_down=True)
    ssot_ag = hub / ".agents" / "plugins" / "nk-gate" / "agents" / "NK-Builder-Agent.md"
    ssot_ag.parent.mkdir(parents=True, exist_ok=True)
    ssot_ag.write_text('---\nname: "NK-Builder-Agent"\ndomain_id: "DOM-03"\ntools: [read_file]\n---\n# SSOT\n', encoding="utf-8")
    twin_bad = idx.audit_twin_manifest_parity()["passed"]
    ssot_path = idx.scan_native_agents()["NK-Builder-Agent"]["path"]
    (hub_d / ".staging").mkdir(parents=True, exist_ok=True)
    (hub_d / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/agents/NK-Builder-Agent/agent.md"]), encoding="utf-8")

    hub_cli, sc_cli = _setup_manifest_hub(tmp_path / "cli")
    rc_sv, out_sv, _ = call_script_main_captured(mod, ["--root", str(hub_cli), "--sync-registry", "--verify-registry", "--json"])
    rc_svh, out_svh, _ = call_script_main_captured(mod, ["--root", str(hub_cli), "--sync-registry", "--sync-staging", "--verify-registry", "--json"])
    sc_cli.unlink()
    rc_rf, out_rf, _ = call_script_main_captured(mod, ["--root", str(hub_cli), "--sync-registry", "--json"])
    rc_vf, out_vf, _ = call_script_main_captured(mod, ["--root", str(hub_cli), "--verify-registry", "--json"])
    rc_rd, out_rd, _ = call_script_main_captured(mod, ["--root", str(hub_cli), "--sync-registry", "--sync-staging", "--allow-ratchet-down", "--verify-registry", "--json"])
    (hub_cli / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")
    (hub_cli / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")
    mod.NKRegistryIndexer._MANIFEST_CACHE.clear()
    idx_cli = mod.NKRegistryIndexer(workspace_root=hub_cli, global_config_dir=tmp_path / "gcfg_cli")

    got_sync = [
        sync_res["passed"], sync_res["sync_staging"], len(sync_res["shards_written"]), mf_bytes <= 3150, dom00["global_hygiene_profile"],
        rehydrated is not None and "worker_mod.py" in rehydrated["scripts_index"], "NK-Builder-Agent" in (rehydrated or {}).get("native_agents_index", {}),
        str(ts1).endswith("Z"), drift_res["passed"], drift_res["status"], any("Drift SHA-256" in m for m in drift_res["issues"]), repair_res["passed"], repaired_ver["status"],
    ]
    got_cli = [
        ratchet_blk["passed"], ratchet_blk["error_code"], ratchet_ok["passed"], twin_bad, ssot_path,
        ".agents/agents/NK-Builder-Agent/agent.md" in idx_d._load_staging_deleted_paths(), "NK-Builder-Agent" not in idx_d.scan_native_agents(),
        [rc_sv, rc_svh, rc_rf, rc_vf, rc_rd], json.loads(out_sv)["verify_status"], json.loads(out_svh)["sync_staging"],
        "ERR_REGISTRY_RATCHET_DOWN" in out_rf, "DRIFT_DETECTED" in out_vf, json.loads(out_rd)["verify_status"], idx_cli.load_manifest(),
    ]
    assert got_sync == [True, True, 7, True, {"portable": True}, True, True, True, False, "DRIFT_DETECTED", True, True, "VALID"]
    assert got_cli == [False, "ERR_REGISTRY_RATCHET_DOWN", True, False, ".agents/plugins/nk-gate/agents/NK-Builder-Agent.md", True, True, [0, 0, 1, 1, 0], "VALID", True, True, True, "VALID", None]


def _setup_int_integrity_ws(tmp_path: Path) -> Tuple[Path, Path]:
    ws_int = tmp_path / "int_ws"
    stg_int = ws_int / ".staging"
    (ws_int / "scripts" / "schemas").mkdir(parents=True)
    (ws_int / "scripts" / "schemas" / "c1.py").write_text("X = 1\n", encoding="utf-8")
    (ws_int / "scripts" / "prod_del.py").write_text("Z = 3\n", encoding="utf-8")
    (stg_int / "scripts" / "schemas").mkdir(parents=True)
    (stg_int / "scripts" / "schemas" / "c1.py").write_text("X = 99\n", encoding="utf-8")
    (stg_int / ".agents" / "agents" / "NK-Builder-Agent").mkdir(parents=True)
    (stg_int / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md").write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file]\n---\n', encoding="utf-8")
    (ws_int / ".agents" / "agents" / "NK-Del-Agent").mkdir(parents=True)
    (ws_int / ".agents" / "agents" / "NK-Del-Agent" / "agent.md").write_text("---\nname: Del\n---\n", encoding="utf-8")
    (stg_int / ".deleted_files.json").write_text(json.dumps(["scripts/prod_del.py", ".agents/agents/NK-Del-Agent/agent.md"]), encoding="utf-8")
    (ws_int / ".agents" / "skills" / "DelSkill").mkdir(parents=True)
    (ws_int / ".agents" / "skills" / "DelSkill" / "SKILL.md").write_text("# del\n", encoding="utf-8")
    (stg_int / ".agents" / "skills" / "NK-Builder-Skill").mkdir(parents=True)
    (stg_int / ".agents" / "skills" / "NK-Builder-Skill" / "SKILL.md").write_text("# stg\n", encoding="utf-8")
    (ws_int / "nk_docs_and_setup").mkdir()
    (ws_int / "nk_docs_and_setup" / "guide.md").write_text("# G\n", encoding="utf-8")
    (ws_int / "nk_docs_and_setup" / "skip.zip").write_bytes(b"PK")
    (ws_int / "nk_genome").mkdir()
    return ws_int, stg_int


def test_g3_int_registry_metadata_skills_and_integrity(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033][C-039][C-085] Copre extract_script_metadata_impl, collect_internal_integrity_index, skills scan e subagent."""
    from _internal.nk_session_handoff import registry_taxonomy as me

    sc_dir = tmp_path / "scripts"
    (sc_dir / "_internal" / "my_tool").mkdir(parents=True)
    (sc_dir / "_internal" / "my_tool" / "cli.py").write_text('OPT = "--from-internal"\n', encoding="utf-8")
    tool = sc_dir / "my_tool.py"
    tool.write_text('"""Modulo: my_tool.py\n@domain_id: DOM-02\n"""\ndef build(p) -> None:\n    p.add_argument("--direct-flag")\n', encoding="utf-8")
    m_cache: Dict[Tuple[str, int, int], Dict[str, object]] = {}
    meta1 = me.extract_script_metadata_impl(tool, meta_cache=m_cache)
    tool_fb = sc_dir / "my_fb.py"
    (sc_dir / "_internal" / "my_fb").mkdir(parents=True)
    (sc_dir / "_internal" / "my_fb" / "sub.py").write_text('FLAG = "--sub-flag"\n', encoding="utf-8")
    tool_fb.write_text('__nk_domain__ = "DOM-04"\n# ' + ("x" * 280) + "\n", encoding="utf-8")
    meta_fb = me.extract_script_metadata_impl(tool_fb, meta_cache=m_cache)

    ws_int, stg_int = _setup_int_integrity_ws(tmp_path)
    mod = load_nk_script_module("nk_session_handoff")
    idx = mod.NKRegistryIndexer(workspace_root=ws_int, global_config_dir=tmp_path / "gcfg")
    scs, ags, docs = idx.scan_scripts(), idx.scan_native_agents(), idx.scan_docs_and_setup()
    idx_map = me.collect_internal_integrity_index(ws_int, stg_int, deleted_paths={"scripts/schemas/del.py"})

    leg = tmp_path / "leg_ws"
    (leg / "genome").mkdir(parents=True)
    sk_content = "---\nname: NK-Sample\nread_only: true\nrouting_keywords: [\"alpha\", \"beta\"]\npriority_keywords: [bad_json, gamma]\ncli_scripts: s1.py, s2.py\ntools:\n  - read_file\n  - run_command\n---\n<yaml_metadata_card>\nrole_identity: \"Tester\"\ndomain_id: \"DOM-04\"\nversion: \"1.0.0\"\nsector: \"AUDIT\"\nenable_mcp_tools: true\n</yaml_metadata_card>\n[Doc](references/guide.md) [Dup](references/guide.md)\n"
    sk_meta = me.parse_skill_metadata_impl(sk_content)

    got_meta = [
        meta1["domain_id"], meta1["cli_flags"], meta_fb["domain_id"], "--sub-flag" in meta_fb["cli_flags"],
        me.extract_script_metadata_impl(tool_fb, meta_cache=m_cache) is meta_fb,
        "scripts/schemas/c1.py" in idx_map["files"], "schemas/c1.py" in scs, scs["schemas/c1.py"]["source_layer"], "prod_del.py" not in scs,
        "NK-Builder-Agent" in ags, "NK-Del-Agent" not in ags,
        "NK-Builder-Skill" in idx._collect_priority_skills(), "guide.md" in docs and "skip.zip" not in docs, idx.resolve_genome_dir(leg),
    ]
    got_sub = [
        sk_meta["read_only"], sk_meta["enable_mcp_tools"], sk_meta["domain_id"], sk_meta["routing_keywords"], sk_meta["auxiliary_links"],
        me.resolve_skill_native_subagent_impl("Any", "DOM-01", {"native_subagent": "Custom"}),
        me.resolve_skill_native_subagent_impl("NK-Agent-Instruction-Forge", "DOM-03"),
        me.resolve_skill_native_subagent_impl("NK-Ideator", "DOM-02"),
        me.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-04"),
        me.resolve_skill_native_subagent_impl("X", "DOM-01"),
        me.resolve_skill_native_subagent_impl("X", "DOM-05"),
        me.resolve_skill_native_subagent_impl("X", "DOM-99"),
    ]
    assert got_meta == ["DOM-02", ["--direct-flag"], "DOM-04", True, True, True, True, "staging", True, True, True, True, True, (leg / "genome", True)]
    assert got_sub == [True, True, "DOM-04", ["alpha", "beta"], ["references/guide.md"], "Custom", "NK-Builder-Agent", "NK-Specifier-Agent", "NK-RSI-Auditor", "Orchestrator-Direct", "NK-Scribe-Agent", "NK-Builder-Agent"]


def test_g3_int_registry_governance_verify_hygiene_and_rehydrate(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033][C-034][C-039][C-085] Copre verify strutturale, nk-gate SSOT, EOL sha256, GT-14, budget shard, rehydrate e hygiene."""
    from _internal.nk_session_handoff import cli as sr

    mod = load_nk_script_module("nk_session_handoff")
    hub, _ = _setup_manifest_hub(tmp_path)
    (hub / "scripts" / "schemas").mkdir(parents=True)
    (hub / "scripts" / "_internal" / "demo").mkdir(parents=True)
    (hub / "scripts" / "_internal" / "demo" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (hub / "nk_tracking").mkdir(parents=True)
    gate_dir = hub / ".agents" / "plugins" / "nk-gate"
    (gate_dir / "agents").mkdir(parents=True)
    (gate_dir / "plugin.json").write_text('{"name":"nk-gate"}', encoding="utf-8")
    ag_src = _read_text(hub / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md")
    (gate_dir / "agents" / "NK-Builder-Agent.md").write_text(ag_src, encoding="utf-8")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()
    ver_clean = idx.verify()["passed"]

    mf_path = hub / "nk_genome" / "nk_registry_manifest.json"
    bad_mf = _read_json(mf_path)
    bad_mf.pop("shards", None)
    bad_mf.pop("global_hygiene_profile", None)
    bad_mf["domains"].pop("DOM-05", None)
    bad_mf["skills_index"], bad_mf["scripts_index"] = {}, {}
    mf_path.write_text(json.dumps(bad_mf), encoding="utf-8")
    mod.NKRegistryIndexer._MANIFEST_CACHE.clear()
    res_struct = idx.verify()

    idx.sync()
    (gate_dir / "agents" / "NK-Builder-Agent.md").write_text(ag_src + "\n# Drift\n", encoding="utf-8")
    res_dr = idx.verify()
    idx.sync()
    (hub / "nk_genome" / "shards" / "DOM-00.json").unlink()
    (hub / "nk_genome" / "shards" / "DOM-01.json").write_text("{" + ('"x":1,' * 1200) + '"z":1}', encoding="utf-8")
    (hub / "nk_tracking" / "internal_integrity_index.json").write_text(json.dumps({"files": {"scripts/_internal/demo/obs.py": {"kind": "internal", "sha256": "0" * 64}}}), encoding="utf-8")
    res_sh = idx.verify()

    crlf_f = tmp_path / "eol.txt"
    crlf_f.write_bytes(b"line1\r\nline2\r\n")
    lf_sha = hashlib.sha256(b"line1\nline2\n").hexdigest()
    bad_aud = hub / ".agents" / "agents" / "NK-RSI-Auditor" / "agent.md"
    bad_aud.parent.mkdir(parents=True)
    bad_aud.write_text("---\nname: NK-RSI-Auditor\nenable_subagent_tools: true\nenable_mcp_tools: true\ntools: [write_file, mcp_foo]\n---\n", encoding="utf-8")
    gt_issues = "\n".join(idx._audit_gt14_crit01_entries({"NK-RSI-Auditor": (bad_aud, bad_aud.stat())}, {}))

    stg_mf = hub / ".staging" / "nk_genome" / "nk_registry_manifest.json"
    stg_mf.parent.mkdir(parents=True)
    (hub / "nk_genome" / "shards" / "DOM-06.json").write_text('{"release": "1.0"}', encoding="utf-8")
    (hub / "nk_genome" / "shards" / "DOM-02.json").write_text(json.dumps({"skills_index": {"S2": {"description": "d"}}, "scripts_index": {"x.py": {"loc": 1}}, "native_agents_index": {"A2": {"domain_id": "DOM-02"}}, "intent_dispatch_table": {"k_str": "mode_a"}}), encoding="utf-8")
    rehy = sr.rehydrate_manifest_from_shards(stg_mf, {"domains": {"DOM-02": {"name": "ARCH"}}, "shards": {"DOM-06": "shards/DOM-06.json", "DOM-02": "shards/DOM-02.json", "MISS": "shards/NONE.json"}})

    gws = tmp_path / "gws"
    (gws / "skills" / idx.GCP_DATA_SKILLS[0]).mkdir(parents=True)
    (gws / "skills" / idx.GCP_DATA_SKILLS[0] / "SKILL.md").write_text("---\nname: g\n---\n", encoding="utf-8")
    (gws / "plugins" / "science").mkdir(parents=True)
    (gws / "plugins" / "science" / "plugin.json").write_text('{"name":"science"}', encoding="utf-8")
    hyg = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=gws).scan_global_hygiene_profile(1)

    got = [
        ver_clean, res_struct["passed"], "global_hygiene_profile" in "\n".join(res_struct["issues"]), "DOM-05" in "\n".join(res_struct["issues"]),
        res_dr["passed"], any("Drift SHA-256" in i for i in res_dr["issues"]), "DOM-00.json mancante" in "\n".join(res_sh["issues"]), "supera il limite" in "\n".join(res_sh["issues"]), idx._verify_shards_budget(tmp_path / "no_g"),
        idx._sha256_matches_eol_normalized(crlf_f, "wrong", lf_sha), idx._sha256_matches_eol_normalized(tmp_path / "miss.txt", "a", ""),
        "RULE-01" in gt_issues, "CRIT-01" in gt_issues, idx.verify_gt14_crit01_governance()["passed"],
        rehy["release_meta"]["release"], "k_str" in rehy["intent_dispatch_table"], hyg["config_exists"], hyg["external_skills_count"] >= 1, hyg["context_pollution_detected"],
    ]
    assert got == [True, False, True, True, False, True, True, True, [], True, False, True, True, False, "1.0", True, True, True, True]


def _run_int_m16_single_ssot(tmp_path: Path, version: str, catalog: Any, sg: Any) -> List[Any]:
    hub = tmp_path / "m16" / "NK_Hub"
    sk_dir = hub / ".agents" / "skills" / "NK-Builder-Skill"
    sk_dir.mkdir(parents=True)
    (sk_dir / "SKILL.md").write_text('---\nname: "NK-Builder-Skill"\nversion: "1.0.0-Generation"\ndomain_id: "DOM-03"\ntools: [read_file]\nenable_mcp_tools: false\n---\n', encoding="utf-8")
    (hub / "scripts").mkdir()
    (hub / "scripts" / "sample_tool.py").write_text('"""Sample.\n@domain_id: DOM-03\n"""\ndef run() -> int:\n    return 1\n', encoding="utf-8")
    (hub / "nk_genome").mkdir()
    ag_dir = hub / ".agents" / "plugins" / "nk-gate" / "agents"
    ag_dir.mkdir(parents=True)
    for idx_a in range(6):
        (ag_dir / f"NK-Agent-{idx_a}.md").write_text(f"---\nname: NK-Agent-{idx_a}\ntools: [read_file]\nenable_mcp_tools: false\n---\n", encoding="utf-8")
    (hub / "nk_docs_and_setup").mkdir()
    cnt = catalog.get_catalog_counts(hub)
    doc_txt = f"Version `{version}` | `{cnt['skills']}` `skill` | `{cnt['agents']}` `sub-agenti` | `{cnt['dashboard_nodes']}` `nodi`\n"
    (hub / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text(doc_txt, encoding="utf-8")
    rb_m = hub.parent / ".agents" / "AGENTS.md"
    rb_m.parent.mkdir(parents=True)
    rb_m.write_bytes(doc_txt.replace("\n", "\r\n").encode("utf-8"))
    chk_m = SimpleNamespace(workspace_root=hub, stage_dir=hub / ".staging", _resolve_overlay_file=lambda rel: sg.resolve_overlay_file(hub, rel))
    _, miss_ok = sg._check_root_bridge_parity(chk_m)
    rb_m.write_text(doc_txt + "drift\n", encoding="utf-8")
    _, miss_bad = sg._check_root_bridge_parity(chk_m)
    idx_m = load_nk_script_module("nk_session_handoff").NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg_m")
    sync_m, gt14_m = idx_m.sync(), idx_m.verify_gt14_crit01_governance()
    mf_m = hub / "nk_genome" / "nk_registry_manifest.json"
    return [miss_ok, "root_bridge_AGENTS.md_sha256_parity" in miss_bad, sync_m["passed"], mf_m.stat().st_size <= 3150, _read_json(mf_m)["global_hygiene_profile"], gt14_m["passed"], gt14_m["agents_checked"]]


def _run_int_scaffolder_retrofit(tmp_path: Path, scaffolder_cli: Any) -> List[Any]:
    proj = tmp_path / "AppRetro"
    (proj / "genome").mkdir(parents=True)
    (proj / "genome" / "implementation_plan.md").write_text("# Legacy Plan\n", encoding="utf-8")
    sc = scaffolder_cli.ExternalProjectScaffolder("AppRetro", proj, retrofit=True)
    res_ret = sc.retrofit(dry_run=False)
    res_skip, res_force = sc.scaffold(retrofit=False, dry_run=False, force=False), sc.scaffold(retrofit=False, dry_run=False, force=True)
    err_ads = _run_expect_error(scaffolder_cli.ExternalProjectScaffolder, "BadADS", Path(f"{tmp_path}/sub:ads"))
    err_on = _run_expect_error(scaffolder_cli.ExternalProjectScaffolder, "BadOn", tmp_path / "NK Proget" / "Online" / "app")
    rc_ok, out_ok, _ = call_script_main_captured(scaffolder_cli, ["--name", "CliDry", "--target", str(tmp_path / "CliDry"), "--dry-run", "--json"])
    rc_bad, _, _ = call_script_main_captured(scaffolder_cli, ["--name", "Bad.", "--target", str(tmp_path / "bad_t")])
    return [res_ret["status"], res_ret["mode"], "# Legacy Plan" in _read_text(proj / "nk_genome" / "implementation_plan.md"), res_skip["skipped_existing_count"] > 0, res_force["created_files_count"] > 0, "Alternate Data Stream" in err_ads, "NK_PROGET_ONLINE_READONLY" in err_on, rc_ok, json.loads(out_ok)["status"], rc_bad]


def test_g3_int_ssot_governance_somega_and_scaffolder(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-038][C-040][C-084][C-085][S-OMEGA] Copre check_ssot_governance, M-16/M-17 6 agenti SSOT e scaffolder retrofit/CLI."""
    import _internal.external_project_scaffolder as scaffolder_cli
    from _internal.nk_common import VERSION, catalog
    from _internal.nk_session_bootstrap import preflight_ssot as sg

    ws = tmp_path / "sg_root" / "NK_Hub"
    (ws / ".agents" / "skills" / "S1").mkdir(parents=True)
    (ws / ".agents" / "agents" / "A1").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("# Generation\n## [RULE-01] A\n## [RULE-01] B\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S1" / "SKILL.md").write_text("version: 0.0.1\nRef [RULE-99]\n", encoding="utf-8")
    (ws / ".agents" / "agents" / "A1" / "agent.md").write_text(f"Version {VERSION}\n", encoding="utf-8")
    (ws / "nk_tracking").mkdir()
    (ws / "nk_tracking" / "quality_baseline.json").write_text("{bad", encoding="utf-8")
    (ws / "nk_genome").mkdir()
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")
    rb = ws.parent / ".agents" / "AGENTS.md"
    rb.parent.mkdir(parents=True)
    rb.write_text("outdated bridge\n", encoding="utf-8")
    chk = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    chk._resolve_overlay_file = lambda rel: sg.resolve_overlay_file(ws, rel)
    res_bad = sg.check_ssot_governance(chk)

    (ws / ".agents" / "AGENTS.md").write_text(f"# NK Hub Generation {VERSION}\n## [RULE-01] Ok\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S1" / "SKILL.md").write_text(f'---\nversion: "{VERSION}"\ndashboard_node: "1"\n---\n', encoding="utf-8")
    (ws / ".agents" / "agents" / "A1" / "agent.md").write_text(f'---\nversion: "{VERSION}"\n---\n', encoding="utf-8")
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": VERSION}), encoding="utf-8")
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"version": VERSION, "skills_index": {"S1": {"dashboard_node": "1"}}, "native_agents_index": {"A1": {}}}), encoding="utf-8")
    rb.write_text(f"{VERSION}\n1 skill\n1 sub-agenti\n1 nodi\n", encoding="utf-8")
    res_ok = sg.check_ssot_governance(chk)

    got_sg = [res_bad["passed"], res_bad["duplicate_rule_ids"], "RULE-99" in res_bad["orphan_rule_refs"], res_bad["root_bridge_synced"], res_ok["passed"], res_ok["root_bridge_synced"], sg.get_expected_skills_count(ws)]
    assert got_sg == [False, ["RULE-01"], True, False, True, True, 1]
    assert _run_int_m16_single_ssot(tmp_path, VERSION, catalog, sg) == [[], True, True, True, {}, True, 6]
    assert _run_int_scaffolder_retrofit(tmp_path, scaffolder_cli) == ["SUCCESS", "retrofit", True, True, True, True, True, 0, "DRY_RUN", 1]


def _run_int_polyglot_and_cache_mgr(tmp_path: Path, AtomicCacheManager: Any, RepoMapConfig: Any, fr: Any, ResilientParser: Any) -> List[Any]:
    broken_py = "def healthy_fn(x: int) -> int:\n    return x + 1\n\ndef partial_broken(a: int, b: str\n    invalid syntax here ???\n"
    tree, warnings = ResilientParser.parse_safe(broken_py, filename="broken.py")
    fn_names = [n.name for n in getattr(tree, "body", []) if hasattr(n, "name")]
    ws = tmp_path / "poly"
    ws.mkdir()
    (ws / "app.py").write_text("def core_entry() -> int:\n    return 1\n", encoding="utf-8")
    view_tsx = ws / "view.tsx"
    view_tsx.write_text("export function WidgetPanel() { return 1; }\n", encoding="utf-8")
    (ws / "style.css").write_text(".panel-card { color: red; }\n", encoding="utf-8")
    cfg = RepoMapConfig(max_tokens=1024, polyglot=True, cache_dir=str(tmp_path / "map_cache.json"))
    r1 = fr.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    r2 = fr.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    view_tsx.write_text("export function WidgetPanel() { return 1; }\nexport function UpdatedBanner() { return 2; }\n", encoding="utf-8")
    r3 = fr.RepoMapGenerator.generate(root_dir=ws, config=cfg)

    cfile = tmp_path / "nested" / "c.json"
    dir_path = tmp_path / "is_a_dir"
    dir_path.mkdir()
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    return [
        tree is not None, len(warnings) >= 1, "healthy_fn" in fn_names, "partial_broken" in fn_names,
        r1.files_scanned, r1.cached_hits, "WidgetPanel" in r1.content, r2.cached_hits == r2.files_scanned, r3.cached_hits < r3.files_scanned, "UpdatedBanner" in r3.content,
        AtomicCacheManager.save_atomic({"v": "1"}, cfile), AtomicCacheManager.load_safe(cfile)["v"],
        AtomicCacheManager.save_atomic({"a": 1}, dir_path, max_retries=1), AtomicCacheManager.load_safe(tmp_path / "miss.json"), AtomicCacheManager.load_safe(bad_json, max_retries=1),
    ]


def _run_int_facade_and_slicer(tmp_path: Path, fr: Any, SymbolGraph: Any, SymbolNode: Any, SymbolType: Any, KarpathySurgicalSlicer: Any, mapper: Any) -> List[Any]:
    ws_fr = tmp_path / "fr_ws"
    pkg = ws_fr / "scripts" / "_internal" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("from .a import alpha\n", encoding="utf-8")
    (pkg / "a.py").write_text("from .b import beta\ndef alpha():\n    return 1\n", encoding="utf-8")
    (pkg / "b.py").write_text('_LAZY_EXPORT_MAP = {"beta": ("..pkg.c", "beta")}\nfrom .a import alpha\n', encoding="utf-8")
    (pkg / "c.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    fac = ws_fr / "scripts" / "fac.py"
    fac.write_text("from _internal.pkg import alpha, beta\n", encoding="utf-8")
    fr_nodes, _, _, _ = fr.extract_python_module_symbols(fac, "scripts/fac.py", _read_text(fac), root_dir=ws_fr)
    reg_mod, boot_mod = load_nk_script_module("nk_session_handoff"), load_nk_script_module("nk_session_bootstrap")
    lazy_ok = all(
        hasattr(importlib.import_module(t[0] if isinstance(t, tuple) else t), t[1] if isinstance(t, tuple) else k)
        for m in (reg_mod, boot_mod, mapper) for k, t in getattr(m, "_LAZY_EXPORT_MAP", {}).items()
    )
    g = SymbolGraph()
    g.add_node(SymbolNode(id="c1", name="Box", symbol_type=SymbolType.CLASS, module_path="m.py", line_start=1, line_end=10, signature="class Box:"))
    g.add_node(SymbolNode(id="m_foc", name="f", symbol_type=SymbolType.METHOD, parent_id="c1", module_path="m.py", line_start=2, line_end=3, raw_source="def f(self): return 1"))
    g.add_node(SymbolNode(id="m_ret", name="r", symbol_type=SymbolType.METHOD, parent_id="c1", module_path="m.py", line_start=4, line_end=5, signature="def r(self):", docstring="RDoc"))
    g.add_node(SymbolNode(id="fn1", name="fn", symbol_type=SymbolType.FUNCTION, module_path="m.py", line_start=13, line_end=14, docstring="FDoc"))
    g.add_node(SymbolNode(id="const1", name="K", symbol_type=SymbolType.CONSTANT, module_path="m.py", line_start=15, line_end=15, signature="K = 1"))
    sl_out, sl_col, _ = KarpathySurgicalSlicer._render_slice_nodes([], g, {"c1", "m_foc"}, {"m_ret", "fn1", "const1"}, True)
    return [
        {"alpha", "beta"}.issubset({n.name for n in fr_nodes}), fr.are_internal_deps_fresh(None), fr.are_internal_deps_fresh("bad"),
        fr._resolve_internal_file("os", []), fr._resolve_relative_module("_internal.pkg", "sub", 0, pkg / "__init__.py"), fr.is_file_stamp_valid(tmp_path / "no.py", 1, 1, "a"),
        "NKRegistryIndexer" in reg_mod.__dir__(), "AttributeError:" in _run_expect_error(getattr, reg_mod, "NON_EXISTENT_G3"),
        boot_mod._parse_iso_epoch("2026-01-01T00:00:00Z") > 0, "AttributeError:" in _run_expect_error(getattr, boot_mod, "NON_EXISTENT_G3"),
        lazy_ok, "RDoc" in sl_out, "FDoc" in sl_out, "K = 1" in sl_out, "m_ret" in sl_col,
    ]


def test_g3_int_ast_repo_mapper_polyglot_cache_and_facades(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033][C-035][C-036][C-037] Copre polyglot parse/cache, AtomicCacheManager, CLI --repo-map, facade resolver, slicer e script facades."""
    from _internal.ast_repo_mapper import AtomicCacheManager, RepoMapConfig, SymbolGraph, SymbolNode, SymbolType, generator as fr
    from _internal.ast_repo_mapper.ranking_and_slicing import KarpathySurgicalSlicer, ResilientParser

    ws_cli = tmp_path / "arm_cli_ws"
    (ws_cli / "scripts").mkdir(parents=True)
    (ws_cli / "scripts" / "cli_sym.py").write_text("def cli_target_fn() -> int:\n    return 9\n", encoding="utf-8")
    mapper = load_nk_script_module("ast_guard_validator")
    snap = tmp_path / "snap" / "out.md"
    _, out_sym, _ = call_script_main_captured(mapper, ["--repo-map", "--root", str(ws_cli), "--symbol", "cli_target_fn"])
    _, out_json, _ = call_script_main_captured(mapper, ["--root", str(ws_cli), "--repo-map", "--json", "--focus-files", "scripts/cli_sym.py", "--mode", "generation_mode_c"])
    _, out_snap, _ = call_script_main_captured(mapper, ["--repo-map", "--root", str(ws_cli), "--snapshot-out", str(snap)])

    poly_res = _run_int_polyglot_and_cache_mgr(tmp_path, AtomicCacheManager, RepoMapConfig, fr, ResilientParser)
    fac_res = _run_int_facade_and_slicer(tmp_path, fr, SymbolGraph, SymbolNode, SymbolType, KarpathySurgicalSlicer, mapper)
    cli_res = [json.loads(out_sym)["found"], "cli_target_fn" in json.loads(out_json)["content"], snap.is_file(), "[+] Snapshot saved" in out_snap]

    assert poly_res == [True, True, True, True, 3, 0, True, True, True, True, True, "1", False, None, None]
    assert cli_res == [True, True, True, True]
    assert fac_res == [True, True, False, None, "sub", False, True, True, True, True, True, True, True, True, True]
