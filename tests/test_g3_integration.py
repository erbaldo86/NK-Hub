# -*- coding: utf-8 -*-
"""Test Grid G3 Integration: C-032, C-034, C-037."""

from __future__ import annotations

import json
import time
from pathlib import Path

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
    """Verifica C-034a: integrita manifesto slim, 7 shard e reidratazione checksum."""
    mod = load_nk_script_module("nk_registry_indexer")
    hub, _ = _setup_manifest_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")

    sync_res = idx.sync(sync_staging=True)
    assert sync_res["passed"] is True
    assert sync_res["sync_staging"] is True
    assert len(sync_res["shards_written"]) == 7

    stg_manifest = hub / ".staging" / "nk_genome" / "nk_registry_manifest.json"
    assert stg_manifest.is_file()
    assert (hub / ".staging" / "nk_genome" / "shards" / "DOM-03.json").is_file()

    rehydrated = idx.load_manifest()
    assert rehydrated is not None
    assert "worker_mod.py" in rehydrated["scripts_index"]
    assert "NK-Builder-Agent" in rehydrated["native_agents_index"]
    assert len(rehydrated["scripts_index"]["worker_mod.py"]["sha256"]) == 64
    assert idx.verify()["passed"] is True


def test_c034_manifest_drift_detection_and_repair(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-034b: rilevamento drift SHA-256/strutturale e ripristino via sync."""
    mod = load_nk_script_module("nk_registry_indexer")
    hub, sc_file = _setup_manifest_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")

    assert idx.sync()["passed"] is True
    assert idx.verify()["status"] == "VALID"

    sc_file.write_text(
        '"""Worker.\n@domain_id: DOM-03\n"""\n\ndef work() -> str:\n    return "drift_changed"\n',
        encoding="utf-8",
    )
    drift_res = idx.verify()
    assert drift_res["passed"] is False
    assert drift_res["status"] == "DRIFT_DETECTED"
    assert any("Drift SHA-256" in msg for msg in drift_res["issues"])

    repair_res = idx.sync()
    assert repair_res["passed"] is True
    repaired_ver = idx.verify()
    assert repaired_ver["passed"] is True
    assert repaired_ver["status"] == "VALID"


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
    """[C-038] Copre _inspect_tail_resilience_risks chunked backscan e _build_context_warning."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    monkeypatch.setattr(rt, "BINARY_CHUNK_SIZE", 256)
    tr = tmp_path / "big.jsonl"
    lines = [json.dumps({"type": "USER_INPUT", "input_tokens": 12000, "cache_read_tokens": 1000})]
    lines.extend(json.dumps({"type": "USER_INPUT", "content": f"step_{i}"}) for i in range(14))
    tr.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = rt._inspect_tail_resilience_risks(tr, now_ts=time.time())
    assert res["effective_context_tokens"] == 13000

    assert "10 steps" in (rt._build_context_warning("YELLOW", 10, 5000, {}) or "")
    assert "14,000 tokens" in (rt._build_context_warning("WARN", 10, 5000, {"effective_context_tokens": 14000}) or "")
    assert "RPC burst" in (rt._build_context_warning("GREEN", 2, 100, {"rpc_stream_burst_risk": True}) or "")
    assert rt._build_context_warning("GREEN", 2, 100, {}) is None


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
    """[C-039] Copre nk_session_bootstrap.main (--json/--force-full/human), __dir__ e mutex name."""
    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_bootstrap_ws(tmp_path)

    rc_j, out_j, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--force-full", "--json", "--conversation-id", "cid_cli1"])
    assert rc_j == 0 and json.loads(out_j)["status"] == "PASS"

    rc_h, out_h, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--conversation-id", "cid_cli2"])
    assert rc_h == 0 and "[BOOTSTRAP: PASS" in out_h
    assert "run_bootstrap" in mod.__dir__()
    assert mod.get_canonical_repo_batch_mutex_name(ws).startswith("Global\\")


@pytest.mark.integration
def test_g3_me_extract_script_metadata_cache_and_fallback_flags(tmp_path: Path) -> None:
    """[C-033] Copre extract_script_metadata_impl: add_argument, _internal fallback, dom e cache."""
    from _internal.nk_registry_indexer import metadata_extract as me

    sc_dir = tmp_path / "scripts"
    sub_dir = sc_dir / "_internal" / "my_tool"
    sub_dir.mkdir(parents=True)
    (sub_dir / "cli.py").write_text('OPT = "--from-internal"\n', encoding="utf-8")
    tool = sc_dir / "my_tool.py"
    tool.write_text(
        '"""Modulo: my_tool.py\n@domain_id: DOM-02\nDescrizione reale.\n"""\n'
        'def build(p) -> None:\n    p.add_argument("--direct-flag")\n',
        encoding="utf-8",
    )
    m_cache: dict[tuple[str, int, int], dict[str, object]] = {}
    meta1 = me.extract_script_metadata_impl(tool, meta_cache=m_cache)
    assert meta1["domain_id"] == "DOM-02" and meta1["cli_flags"] == ["--direct-flag"]

    tool_fb = sc_dir / "my_fb.py"
    (sc_dir / "_internal" / "my_fb").mkdir(parents=True)
    (sc_dir / "_internal" / "my_fb" / "sub.py").write_text('FLAG = "--sub-flag"\n', encoding="utf-8")
    tool_fb.write_text('__nk_domain__ = "DOM-04"\n# ' + ("x" * 280) + "\n", encoding="utf-8")
    meta_fb = me.extract_script_metadata_impl(tool_fb, meta_cache=m_cache)
    assert meta_fb["domain_id"] == "DOM-04" and "--sub-flag" in meta_fb["cli_flags"]
    assert me.extract_script_metadata_impl(tool_fb, meta_cache=m_cache) is meta_fb


@pytest.mark.integration
def test_g3_me_parse_native_agent_multiline_tools_and_subagent() -> None:
    """[C-033] Copre parse_native_agent_metadata_impl su lista YAML multilinea, subagent e regex fallback."""
    from _internal.nk_registry_indexer import metadata_extract as me

    md_multi = (
        "---\nname: NK-Test-Agent\ndomain_id: DOM-02\nenable_write_tools: true\n"
        "tools:\n  - read_file\n  - invoke_subagent\n---\nBody\n"
    )
    m1 = me.parse_native_agent_metadata_impl(md_multi)
    assert m1["tools"] == ["read_file", "invoke_subagent"]
    assert m1["enable_write_tools"] is True and m1["enable_subagent_tools"] is True

    md_nofm = "name: Plain\ntools: [\n  read_file, edit_file\n]\n"
    m2 = me.parse_native_agent_metadata_impl(md_nofm)
    assert m2["tools"] == ["read_file", "edit_file"] and m2["enable_write_tools"] is True


@pytest.mark.integration
def test_g3_me_collect_internal_integrity_staging_and_deleted(tmp_path: Path) -> None:
    """[C-033] Copre collect_internal_integrity_index con override staging, tombstone e schemas."""
    from _internal.nk_registry_indexer import metadata_extract as me

    ws = tmp_path / "int_ws"
    stg = ws / ".staging"
    (ws / "scripts" / "schemas").mkdir(parents=True)
    (ws / "scripts" / "schemas" / "c1.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "schemas" / "del.py").write_text("Y = 2\n", encoding="utf-8")
    (stg / "scripts" / "schemas").mkdir(parents=True)
    (stg / "scripts" / "schemas" / "c1.py").write_text("X = 99\n", encoding="utf-8")

    idx = me.collect_internal_integrity_index(ws, stg, deleted_paths={"scripts/schemas/del.py"})
    assert "scripts/schemas/c1.py" in idx["files"]
    assert "scripts/schemas/del.py" not in idx["files"]
    assert idx["files"]["scripts/schemas/c1.py"]["kind"] == "schema"


@pytest.mark.integration
def test_g3_ss_collect_priority_skills_staging_and_deleted(tmp_path: Path) -> None:
    """[C-033] Copre load_staging_deleted_paths_impl e collect_priority_skills_impl (staging > prod, deleted)."""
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


@pytest.mark.integration
def test_g3_ss_parse_skill_metadata_multiline_json_and_card() -> None:
    """[C-033] Copre parse_skill_metadata_impl su YAML multilinea, JSON fallback, card e link."""
    from _internal.nk_registry_indexer import skills_scan as ss

    content = (
        "---\nname: NK-Sample\nread_only: true\n"
        'routing_keywords: ["alpha", "beta"]\n'
        "priority_keywords: [bad_json, gamma]\n"
        "cli_scripts: s1.py, s2.py\n"
        "tools:\n  - read_file\n  - run_command\n---\n"
        "<yaml_metadata_card>\nrole_identity: \"Tester\"\ndomain_id: \"DOM-04\"\n"
        "version: \"1.0.0\"\nsector: \"AUDIT\"\nenable_mcp_tools: true\n</yaml_metadata_card>\n"
        "[Doc](references/guide.md) [Dup](references/guide.md) [Res](resources/t.json)\n"
    )
    meta = ss.parse_skill_metadata_impl(content)
    assert (meta["read_only"], meta["enable_mcp_tools"]) == (True, True)
    assert meta["routing_keywords"] == ["alpha", "beta"]
    assert meta["priority_keywords"] == ["bad_json", "gamma"]
    assert meta["cli_scripts"] == ["s1.py", "s2.py"]
    assert meta["tools"] == ["read_file", "run_command"]
    assert meta["auxiliary_links"] == ["references/guide.md", "resources/t.json"]


@pytest.mark.integration
def test_g3_ss_resolve_skill_native_subagent_all_branches() -> None:
    """[C-039] Copre resolve_skill_native_subagent_impl per espliciti, nomi fissi e domini DOM-01..05."""
    from _internal.nk_registry_indexer import skills_scan as ss

    assert ss.resolve_skill_native_subagent_impl("Any", "DOM-01", {"native_subagent": "Custom"}) == "Custom"
    assert ss.resolve_skill_native_subagent_impl("NK-Agent-Instruction-Forge", "DOM-03") == "NK-Builder-Agent"
    assert ss.resolve_skill_native_subagent_impl("NK-Ideator", "DOM-02") == "NK-Arch-Specifier"
    assert ss.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-04") == "NK-RSI-Auditor"
    assert ss.resolve_skill_native_subagent_impl("X", "DOM-01") == "Orchestrator-Direct"
    assert ss.resolve_skill_native_subagent_impl("X", "DOM-05") == "NK-Scribe-Agent"
    assert ss.resolve_skill_native_subagent_impl("X", "DOM-99") == "NK-Builder-Agent"


@pytest.mark.integration
def test_g3_gv_verify_manifest_structural_errors_and_counts(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-039] Copre governance_and_verify verify_impl su chiavi mancanti, domini, dispatch e conteggi."""
    hub = _setup_registry_hub(tmp_path)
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

    res = idx.verify()
    joined = "\n".join(res["issues"])
    assert res["passed"] is False
    assert "global_hygiene_profile" in joined
    assert "DOM-05" in joined
    assert "intent_dispatch_table" in joined
    assert "skill disallineati" in joined
    assert "script disallineati" in joined


@pytest.mark.integration
def test_g3_gv_verify_agent_drift_and_nk_gate_mirrors(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-039] Copre governance_and_verify: drift native_agents e mirror nk-gate agents/rules."""
    hub = _setup_registry_hub(tmp_path)
    (hub / ".agents" / "agents" / "NK-Builder-Agent").mkdir(parents=True)
    ag_md = hub / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md"
    ag_md.write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file]\n---\n', encoding="utf-8")
    mod = load_nk_script_module("nk_registry_indexer")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()

    gate_dir = hub / ".agents" / "plugins" / "nk-gate"
    (gate_dir / "agents").mkdir(parents=True, exist_ok=True)
    (gate_dir / "rules").mkdir(parents=True, exist_ok=True)
    (gate_dir / "agents" / "NK-Builder-Agent.md").unlink(missing_ok=True)
    (gate_dir / "plugin.json").write_text('{"name":"nk-gate"}', encoding="utf-8")
    (hub / ".agents" / "rules").mkdir(parents=True)
    (hub / ".agents" / "rules" / "anti_crash_rules.md").write_text("---\ntitle: r\n---\n# Rules\n", encoding="utf-8")
    (gate_dir / "rules" / "AGENTS.md").write_text("---\ntitle: bad\n---\n# Rules\n", encoding="utf-8")
    ag_md.write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file, write_file]\n---\n', encoding="utf-8")

    res = idx.verify()
    assert res["passed"] is False
    assert any("Mirror nk-gate agents/NK-Builder-Agent.md mancante" in i for i in res["issues"])
    assert any("contiene frontmatter YAML" in i for i in res["issues"])
    assert any("sub-agente nativo" in i for i in res["issues"])


@pytest.mark.integration
def test_g3_gv_verify_clean_nk_gate_and_hash_cache(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-039] Copre verify_impl valido con mirror nk-gate allineati, rules disallineate e _HASH_CACHE."""
    hub = _setup_registry_hub(tmp_path)
    (hub / ".agents" / "agents" / "NK-Builder-Agent").mkdir(parents=True)
    ag_src = '---\nname: "NK-Builder-Agent"\ndomain_id: "DOM-03"\ntools: [read_file]\n---\n' + ("# pad\n" * 60)
    (hub / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md").write_text(ag_src, encoding="utf-8")
    (hub / "scripts" / "big_tool.py").write_text('"""Big.\n@domain_id: DOM-03\n"""\n' + ("X = 1\n" * 60), encoding="utf-8")
    gate_dir = hub / ".agents" / "plugins" / "nk-gate"
    (gate_dir / "agents").mkdir(parents=True, exist_ok=True)
    (gate_dir / "rules").mkdir(parents=True, exist_ok=True)
    (gate_dir / "agents" / "NK-Builder-Agent.md").unlink(missing_ok=True)
    (gate_dir / "plugin.json").write_text('{"name":"nk-gate"}', encoding="utf-8")
    (gate_dir / "agents" / "NK-Builder-Agent.md").write_text(ag_src, encoding="utf-8")
    (hub / ".agents" / "rules").mkdir(parents=True)
    (hub / ".agents" / "rules" / "anti_crash_rules.md").write_text("---\ntitle: r\n---\n# Rules\n", encoding="utf-8")
    (gate_dir / "rules" / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")

    mod = load_nk_script_module("nk_registry_indexer")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()
    assert idx.verify()["passed"] is True

    (gate_dir / "rules" / "AGENTS.md").write_text("# Drift\n", encoding="utf-8")
    res_dr = idx.verify()
    assert res_dr["passed"] is False and any("rules/AGENTS.md disallineato" in i for i in res_dr["issues"])


@pytest.mark.integration
def test_g3_pc_polyglot_js_ts_arrow_nested_braces_and_empty() -> None:
    """[C-035] Copre PolyglotExtractor arrow const, parentesi annidate e extract_call_edges vuoti."""
    from _internal.ast_repo_mapper.polyglot_and_cache import PolyglotExtractor

    ts_src = (
        "export const calc = (a: number) => {\n"
        "  if (a > 0) {\n    return a;\n  }\n  return 0;\n};\n"
        "export function sigOnly(x: number)\n"
    )
    nodes = PolyglotExtractor.extract_symbols("src/calc.ts", ts_src)
    assert len(nodes) == 2 and nodes[0].line_end == 6
    assert PolyglotExtractor.extract_call_edges("src/a.css", ".x { color: red; }") == ([], {})
    assert PolyglotExtractor.extract_call_edges("src/empty.ts", "// comment only\n") == ([], {})


@pytest.mark.integration
def test_g3_pc_polyglot_call_edges_jsx_and_arrow_head() -> None:
    """[C-035] Copre PolyglotExtractor.extract_call_edges su TSX con =>, senza graffe e JSX."""
    from _internal.ast_repo_mapper.polyglot_and_cache import PolyglotExtractor

    tsx_src = (
        "export function Badge() { return null; }\n"
        "export const Card = (p: any) => (<Badge />);\n"
        "export function wrap(a: number)\n  return Badge();\n"
    )
    edges, scope_calls = PolyglotExtractor.extract_call_edges("src/Card.tsx", tsx_src)
    assert "Badge" in scope_calls.get("src/Card.tsx:Card", set())
    assert any(e.source_id == "src/Card.tsx:Card" and e.target_id == "src/Card.tsx:Badge" for e in edges)


@pytest.mark.integration
def test_g3_pc_atomic_cache_manager_errors_and_retries(tmp_path: Path) -> None:
    """[C-035] Copre AtomicCacheManager get_default_cache_path, save_atomic fail e load_safe error."""
    from _internal.ast_repo_mapper.polyglot_and_cache import AtomicCacheManager

    p_def = AtomicCacheManager.get_default_cache_path(tmp_path)
    assert p_def.name.startswith("repo_map_cache_")
    dir_path = tmp_path / "is_a_dir"
    dir_path.mkdir()
    assert AtomicCacheManager.save_atomic({"a": 1}, dir_path, max_retries=1) is False
    assert AtomicCacheManager.load_safe(tmp_path / "missing.json") is None
    assert AtomicCacheManager.load_safe(dir_path, max_retries=1) is None
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    assert AtomicCacheManager.load_safe(bad_json, max_retries=1) is None


@pytest.mark.integration
def test_g3_pc_graduated_skill_adapter_all_modes() -> None:
    """[C-035] Copre GraduatedSkillAdapter.get_token_budget su tutti i profili e blacklist."""
    from _internal.ast_repo_mapper.polyglot_and_cache import GraduatedSkillAdapter

    assert GraduatedSkillAdapter.get_token_budget("NK-Scribe-Memory", "generation_mode_a") == 0
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "generation_mode_c") == 512
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "carbon_mode_b") == 1500
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "argon_mode_a") == 4000
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "vibe") == 256
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "fast") == 512
    assert GraduatedSkillAdapter.get_token_budget("NK-Delta-Architect", "auto") == 1024


@pytest.mark.integration
def test_g3_sg_expected_skills_baseline_and_tombstone_errors(tmp_path: Path) -> None:
    """[C-040] Copre ssot_governance get_expected_skills_count, baseline corrupt e tombstone."""
    from types import SimpleNamespace
    from _internal.preflight_health_check import ssot_governance as sg

    ws = tmp_path / "sg_ws"
    (ws / "nk_genome").mkdir(parents=True)
    mf = ws / "nk_genome" / "nk_registry_manifest.json"
    mf.write_text(json.dumps({"summary": {"total_skills": 13}}), encoding="utf-8")
    assert sg.get_expected_skills_count(ws) == 13
    mf.write_text("{broken", encoding="utf-8")
    assert sg.get_expected_skills_count(ws) == 11
    assert sg._pick_metric_num({}, {}, ("missing",)) is None
    assert sg.normalize_tombstone_rel(".\\scripts\\a.py") == "scripts/a.py"

    bl = ws / "nk_tracking" / "quality_baseline.json"
    bl.parent.mkdir(parents=True)
    bl.write_text("[1,2]", encoding="utf-8")
    chk = SimpleNamespace(workspace_root=ws, baseline_file=bl, _get_expected_skills_count=lambda: 11)
    assert sg.check_baseline_alignment(chk)["passed"] is False
    bl.write_text("{broken", encoding="utf-8")
    assert sg.check_baseline_alignment(chk)["passed"] is False

    del_f = ws / ".staging" / ".deleted_files.json"
    del_f.parent.mkdir(parents=True)
    del_f.write_text(json.dumps({"deleted_files": "not_list"}), encoding="utf-8")
    sg.collect_agents_overlay(chk)
    assert "Invalid .deleted_files.json schema" in chk._last_tombstone_error
    del_f.write_text(json.dumps([123]), encoding="utf-8")
    sg.collect_agents_overlay(chk)
    assert "non-string" in chk._last_tombstone_error
    del_f.write_text("{corrupt", encoding="utf-8")
    sg.collect_agents_overlay(chk)
    assert "Corrupt .deleted_files.json" in chk._last_tombstone_error


@pytest.mark.integration
def test_g3_sg_check_ssot_governance_synthetic_and_tombstone_fail(tmp_path: Path) -> None:
    """[C-040] Copre check_ssot_governance su workspace sintetico, tombstone_error e resolve_overlay_file."""
    from types import SimpleNamespace
    from _internal.preflight_health_check import ssot_governance as sg

    ws = tmp_path / "sg_syn"
    (ws / ".staging").mkdir(parents=True)
    (ws / "prod.txt").write_text("p", encoding="utf-8")
    assert sg.resolve_overlay_file(ws, "prod.txt") == ws / "prod.txt"
    assert sg.resolve_overlay_file(ws, "none.txt") is None

    chk = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    chk._resolve_overlay_file = lambda rel: sg.resolve_overlay_file(ws, rel)
    assert sg.check_ssot_governance(chk)["skipped"] is True

    (ws / ".staging" / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    assert sg.check_ssot_governance(chk)["passed"] is False

    (ws / ".staging" / ".deleted_files.json").unlink()
    (ws / ".agents").mkdir()
    (ws / ".agents" / "AGENTS.md").write_text("plain text without markers\n", encoding="utf-8")
    assert sg.check_ssot_governance(chk)["skipped"] is True
    (ws / ".staging" / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    assert sg.check_ssot_governance(chk)["passed"] is False


@pytest.mark.integration
def test_g3_sg_check_ssot_governance_mismatches_dup_and_orphan_rules(tmp_path: Path) -> None:
    """[C-040] Copre check_ssot_governance: version mismatch, json invalidi, duplicati e rule orfane."""
    from types import SimpleNamespace
    from _internal.preflight_health_check import ssot_governance as sg

    ws = tmp_path / "sg_mis"
    (ws / ".agents" / "skills" / "S1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "S2").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("# Generation\n## [RULE-01] A\n## [RULE-01] B\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S1" / "SKILL.md").write_text("version: 0.0.1\nRef [RULE-99] [RULE-XX]\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S2" / "SKILL.md").write_text("no version here\n", encoding="utf-8")
    (ws / ".agents" / "bin.dat").write_bytes(b"[RULE-88]")
    (ws / "nk_tracking").mkdir()
    (ws / "nk_tracking" / "quality_baseline.json").write_text("{bad", encoding="utf-8")
    (ws / "nk_genome").mkdir()
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")

    chk = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    chk._resolve_overlay_file = lambda rel: sg.resolve_overlay_file(ws, rel)
    res = sg.check_ssot_governance(chk)
    assert res["passed"] is False
    assert res["duplicate_rule_ids"] == ["RULE-01"]
    assert "RULE-99" in res["orphan_rule_refs"] and "RULE-88" not in res["orphan_rule_refs"]
    assert len(res["version_mismatches"]) >= 5


@pytest.mark.integration
def test_g3_sg_check_ssot_governance_root_bridge_check(tmp_path: Path) -> None:
    """[C-040] Copre check_ssot_governance su Root Bridge padre di NK_Hub (mancante e allineato)."""
    from types import SimpleNamespace
    from _internal.preflight_health_check import ssot_governance as sg
    from _internal.preflight_health_check.cleanup_and_wal import VERSION

    ws = tmp_path / "NK_Hub"
    (ws / ".agents" / "skills" / "S1").mkdir(parents=True)
    (ws / ".agents" / "agents" / "A1").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text(f"# NK Hub Generation {VERSION}\n## [RULE-01] Ok\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "S1" / "SKILL.md").write_text(f'---\nversion: "{VERSION}"\ndashboard_node: "1"\n---\n', encoding="utf-8")
    (ws / ".agents" / "agents" / "A1" / "agent.md").write_text(f'---\nversion: "{VERSION}"\n---\n', encoding="utf-8")
    (ws / "nk_tracking").mkdir()
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": VERSION}), encoding="utf-8")
    (ws / "nk_genome").mkdir()
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"version": VERSION, "skills_index": {"S1": {"dashboard_node": "1"}}, "native_agents_index": {"A1": {}}}), encoding="utf-8")

    rb = tmp_path / ".agents" / "AGENTS.md"
    rb.parent.mkdir(parents=True)
    rb.write_text("outdated bridge\n", encoding="utf-8")

    chk = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    chk._resolve_overlay_file = lambda rel: sg.resolve_overlay_file(ws, rel)
    res_bad = sg.check_ssot_governance(chk)
    assert res_bad["passed"] is False and res_bad["root_bridge_checked"] is True and res_bad["root_bridge_synced"] is False

    rb.write_text(f"{VERSION}\n1 skill\n1 sub-agenti\n1 nodi\n", encoding="utf-8")
    res_ok = sg.check_ssot_governance(chk)
    assert res_ok["passed"] is True and res_ok["root_bridge_synced"] is True
