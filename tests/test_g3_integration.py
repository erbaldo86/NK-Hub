# -*- coding: utf-8 -*-
"""Test Grid G3 Integration: C-032, C-034, C-037."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.conftest import load_nk_script_module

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
