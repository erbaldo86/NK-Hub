# -*- coding: utf-8 -*-
"""Fast branch coverage tests for nk_session_handoff registry shards, verify, core & taxonomy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_session_handoff import registry_core as rc
from _internal.nk_session_handoff import registry_shards as rs
from _internal.nk_session_handoff import registry_taxonomy as rt
from _internal.nk_session_handoff import registry_verify_and_render as rvr

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _seed_mini_hub(ws: Path) -> None:
    _write_text(
        ws / ".agents" / "skills" / "NK-Orchestrator" / "SKILL.md",
        "---\n"
        "name: NK-Orchestrator\n"
        "description: Master router skill\n"
        "domain_id: DOM-01\n"
        "thinking_level: HIGH\n"
        "default_mode: mode_a\n"
        "tools: [read_file, grep_search]\n"
        "routing_keywords: [orchestra, router]\n"
        "priority_keywords: [governance]\n"
        "---\n"
        "See [ref](references/guide.md).\n",
    )
    _write_text(
        ws / ".agents" / "skills" / "NK-Security-Auditor" / "SKILL.md",
        "---\n"
        "name: NK-Security-Auditor\n"
        "description: Audit skill\n"
        "domain_id: DOM-04\n"
        "read_only: true\n"
        "tools:\n  - read_file\n"
        "routing_keywords: [audit]\n"
        "---\n"
        "<yaml_metadata_card>\nsector: AUDIT_DAST_AND_RCA\n</yaml_metadata_card>\n",
    )
    _write_text(
        ws / ".agents" / "plugins" / "nk-gate" / "agents" / "NK-RSI-Auditor.md",
        "---\nname: NK-RSI-Auditor\ndescription: RO auditor\ndomain_id: DOM-04\n"
        "tools: [read_file, grep_search]\n---\nBody\n",
    )
    _write_text(
        ws / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md",
        "---\nname: NK-Builder-Agent\ndescription: Builder\ndomain_id: DOM-03\n"
        "tools:\n  - read_file\n  - edit_file\n---\nBody\n",
    )
    _write_text(
        ws / "scripts" / "demo_runner.py",
        '"""Demo runner.\n@domain_id: DOM-03\n"""\nimport argparse\n'
        "class DemoRunner:\n    pass\n"
        "def build():\n    p = argparse.ArgumentParser()\n"
        '    p.add_argument("--check")\n    for f in ("--extra",):\n        p.add_argument(f)\n',
    )
    _write_text(
        ws / "scripts" / "schemas" / "demo_schema.py",
        '"""Schema demo."""\nclass DemoModel:\n    pass\n',
    )
    _write_text(
        ws / "scripts" / "_internal" / "demo_runner" / "sub.py",
        '"""Sub module."""\nFLAG = "--sub-flag"\n',
    )
    _write_text(ws / "nk_docs_and_setup" / "README.md", "# Docs\n")
    _write_text(
        ws / "nk_genome" / "00_GENOME_INDEX.md",
        "# Index\nActive: `1` skill, `1` script, `ADR-0001..0010` and `ADR-0001`..`ADR-0010`.\n",
    )
    _write_text(ws / "DECISIONS.md", "## ADR-0001\nInit\n## ADR-0042\nLatest\n")
    _write_text(ws / "tests" / "test_demo_fast.py", "def test_ok():\n    assert 2 == 2\n")


def test_registry_shards_compaction_entries_and_dom_meta() -> None:
    assert rs._trim_text("short", 10) == "short"
    assert rs._trim_text("a" * 50, 12).endswith("...")

    sk_meta: Dict[str, Any] = {
        "native_subagent": "NK-Builder-Agent",
        "thinking_level": "HIGH",
        "tools": ["read_file"],
        "sha256": "a" * 64,
        "sector": "OTHER",
        "enable_mcp_tools": True,
        "source_layer": "staging",
        "domain_id": "DOM-03",
        "auxiliary_links": ["references/a.md"],
        "loc": 20,
        "path": ".agents/skills/S/SKILL.md",
        "description": "Long description " * 5,
    }
    c0 = rs._compact_skill_entry(sk_meta, "BUILD", mode=0)
    c2 = rs._compact_skill_entry({**sk_meta, "enable_mcp_tools": False}, "OTHER", mode=2)
    assert c0["enable_mcp_tools"] is True
    assert "description" in c0
    assert "sector" not in c2

    sc_meta = {
        "sha256": "b" * 64,
        "cli_flags": [f"--f{i}" for i in range(10)],
        "classes": ["A", "B", "C", "D"],
        "source_layer": "staging",
        "domain_id": "DOM-03",
        "loc": 50,
        "description": "Script desc",
    }
    assert len(rs._compact_script_entry(sc_meta, mode=0, trim_cls=True)["classes"]) == 3
    assert len(rs._compact_script_entry(sc_meta, mode=3, trim_cls=False)["cli_flags"]) == 6
    assert "classes" not in rs._compact_script_entry(sc_meta, mode=2, trim_cls=True)

    ag_meta = {
        "tools": ["read_file"],
        "sha256": "c" * 64,
        "domain_id": "DOM-04",
        "enable_write_tools": True,
        "enable_subagent_tools": False,
        "enable_mcp_tools": False,
        "source_layer": "production",
        "loc": 10,
        "path": "x.md",
        "description": "Auditor",
    }
    a0 = rs._compact_agent_entry(ag_meta, mode=0)
    a1 = rs._compact_agent_entry(ag_meta, mode=1)
    assert a0["enable_subagent_tools"] is False
    assert "enable_subagent_tools" not in a1


def test_registry_shards_overflow_serialization_and_slim_shrink() -> None:
    dom_meta = {
        "name": "BIG",
        "title": "Title",
        "description": "Desc",
        "primary_skill": "NK-Orchestrator",
        "keywords": ["k1", "k2", "k3", "k4", "k5"],
    }
    assert len(rs._apply_shard_dom_meta(dom_meta, mode=2, trim_cls=False)["keywords"]) == 4
    assert len(rs._apply_shard_dom_meta(dom_meta, mode=3, trim_cls=True)["keywords"]) == 2

    routes = rs._build_shard_intents({"kw1": ["SkA", "mode_a"], "kw2": "mode_c"}, "SkDef", mode=1)
    assert len(routes["_routes"]) == 2

    many_sk = {
        f"Sk-{i}": {
            "domain_id": "DOM-01",
            "native_subagent": "A",
            "thinking_level": "HIGH",
            "tools": ["read_file", "grep_search"],
            "sha256": "d" * 64,
            "description": "D" * 40,
            "path": f".agents/skills/Sk-{i}/SKILL.md",
            "loc": 40,
        }
        for i in range(25)
    }
    shard_txt = rs._serialize_domain_shard(
        "DOM-01", dom_meta, many_sk, {}, {}, {"kw": ["Sk-0", "mode_a"]}
    )
    assert json.loads(shard_txt)["domain_id"] == "DOM-01"

    big_docs = {
        f"doc_{i}.md": {
            "relative_path": f"nk_docs_and_setup/doc_{i}.md",
            "size_bytes": 100,
            "sha256": "e" * 64,
        }
        for i in range(45)
    }
    big_ag = {f"Ag-{i}": {"path": f".agents/plugins/nk-gate/agents/Ag-{i}.md"} for i in range(15)}
    d00_txt = rs._build_dom00_json({"docs_and_setup_index": big_docs}, "1.0", "1.0", "M1", big_ag)
    assert json.loads(d00_txt)["domain_id"] == "DOM-00"

    slim_ok: Dict[str, Any] = {
        "version": "1.0",
        "summary": {"total_domains": 5},
        "domains": {
            f"DOM-0{i}": {"name": f"D{i}", "shard": f"shards/DOM-0{i}.json"} for i in range(1, 6)
        },
        "scripts_index": {f"s_{i}.py": {"domain_id": "DOM-03"} for i in range(85)},
        "skills_index": {f"sk_{i}": {"domain_id": "DOM-02"} for i in range(45)},
    }
    rs._shrink_slim_manifest(slim_ok)
    assert len(rs._compact_json(slim_ok).encode("utf-8")) <= rs.MANIFEST_MAX_BYTES

    slim_huge = {"domains": {}, "scripts_index": {}, "skills_index": {}, "blob": "x" * 4000}
    with pytest.raises(ValueError):
        rs._shrink_slim_manifest(slim_huge)


def test_disabled_plugins_and_external_skills_hygiene(tmp_path: Path) -> None:
    cfg = tmp_path / "global_cfg"
    _write_text(cfg / "config.json", json.dumps({"plugins": {"p_off": {"enabled": False}}}))
    _write_text(cfg / "plugins" / "p_dis" / "plugin.json", json.dumps({"disabled": True}))
    _write_text(cfg / "plugins" / "p_bad" / "plugin.json", "{corrupt")
    _write_text(cfg / "skills" / "ext_sk" / "SKILL.md", "# ext\n")
    _write_text(cfg / "plugins" / "p_off" / "skills" / "s1" / "SKILL.md", "# off\n")
    _write_text(cfg / "plugins" / "p_on" / "skills" / "SKILL.md", "# on\n")

    dis = rs._read_disabled_plugins(cfg)
    assert dis == {"p_off", "p_dis"}
    inst, active, srcs = rs._collect_external_skills(cfg, dis)
    assert len(inst) == 3
    assert len(active) == 2
    assert "plugins/p_on" in srcs


def test_gt14_crit01_audit_helpers_and_skill_routes(tmp_path: Path) -> None:
    ro_issues = rvr._audit_single_native_agent(
        "NK-RSI-Auditor",
        {"enable_write_tools": True, "enable_subagent_tools": True, "enable_mcp_tools": True},
        {"tools": ["write_file", "invoke_subagent", "mcp_bad"]},
    )
    assert len(ro_issues) >= 4

    spec_issues = rvr._audit_forbidden_agent_tools(
        "NK-Specifier-Agent", ["run_command", "search_web"]
    )
    assert len(spec_issues) == 2

    sk_issues = rvr._audit_single_skill(
        "NK-Custom", {"enable_mcp_tools": True}, {"tools": ["mcp_foo"]}
    )
    assert len(sk_issues) == 2

    hub_sk = _write_text(
        tmp_path / "hub.md", "---\ndashboard_node: Hub\nrouting_keywords: [a]\n---\n"
    )
    assert rvr._extract_skill_route_tuple("Hub", hub_sk, "DOM-01", {}, ("mode_a",)) is None
    nokw_sk = _write_text(tmp_path / "nokw.md", "---\ndomain_id: DOM-01\n---\n")
    assert rvr._extract_skill_route_tuple("NoKw", nokw_sk, "DOM-01", {}, ("mode_a",)) is None
    ro_sk = _write_text(tmp_path / "ro.md", "---\nread_only: true\nrouting_keywords: [scan]\n---\n")
    route = rvr._extract_skill_route_tuple("Aud", ro_sk, "DOM-04", {}, ("mode_a", "mode_d"))
    assert route is not None and route[3] == "mode_d"


def test_registry_indexer_sync_verify_ratchet_and_drift(tmp_path: Path) -> None:
    ws = tmp_path / "mini_hub"
    cfg = tmp_path / "cfg_clean"
    cfg.mkdir()
    _seed_mini_hub(ws)

    idx = rc.NKRegistryIndexer(workspace_root=ws, global_config_dir=cfg)
    assert idx.verify()["status"] == "MISSING_MANIFEST"

    sync_res = idx.sync()
    assert sync_res["passed"] is True
    assert "DOM-00.json" in sync_res["shards_written"]
    assert "ADR-0042" in (ws / "nk_genome" / "00_GENOME_INDEX.md").read_text(encoding="utf-8")

    ver_res = idx.verify()
    assert ver_res["passed"] is True
    assert idx.verify_gt14_crit01_governance()["passed"] is True
    assert idx.audit_twin_manifest_parity()["passed"] is True

    (ws / "scripts" / "demo_runner.py").unlink()
    ratchet = idx.sync(allow_ratchet_down=False)
    assert ratchet["status"] == "RATCHET_BLOCKED"
    assert idx.sync(allow_ratchet_down=True)["passed"] is True

    _write_text(ws / "nk_genome" / "shards" / "DOM-05.json", "{" + " " * 5000 + "}")
    (ws / "nk_genome" / "shards" / "DOM-00.json").unlink()
    budget_issues = idx._verify_shards_budget(ws / "nk_genome")
    assert len(budget_issues) == 2

    _write_text(ws / "scripts" / "_internal" / "demo_runner" / "sub.py", '"""Mutated."""\nX = 9\n')
    int_issues = idx._verify_internal_integrity()
    assert any("Drift SHA-256" in m for m in int_issues)


def test_registry_taxonomy_parsers_and_subagent_resolution(tmp_path: Path) -> None:
    bad_py = _write_text(tmp_path / "broken.py", '"""@domain_id: DOM-05"""\ndef oops(:\n')
    meta = rt.extract_script_metadata_impl(bad_py)
    assert meta["domain_id"] == "DOM-05"

    assert (
        rt.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-04") == "NK-RSI-Auditor"
    )
    assert rt.resolve_skill_native_subagent_impl("Custom", "DOM-01") == "Orchestrator-Direct"
    assert (
        rt.resolve_skill_native_subagent_impl(
            "Custom", "DOM-01", {"native_subagent": "Override-Ag"}
        )
        == "Override-Ag"
    )
    assert rt._parse_inline_list('["a", "b"]') == ["a", "b"]
    assert rt._parse_inline_list("x, y") == ["x", "y"]
    assert rt.parse_native_agent_metadata_impl("no frontmatter")["tools"] == []
