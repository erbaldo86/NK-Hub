# -*- coding: utf-8 -*-
"""
Suite Integration Grid-7 G6 (C-068..C-070): QBM Benchmark Runner, Skill Golden Evals e E2E Cross-Session.
Modulo: tests/test_g6_integration.py.
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest
from conftest import WORKSPACE_ROOT, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g6]

_tr_mod = load_nk_script_module("nk_transcript_tools")
_qbm_mod = load_nk_script_module("quality_baseline_manager")
_bench_mod = importlib.import_module("_internal.quality_baseline_manager.benchmark_runner")
_qbm_const = importlib.import_module("_internal.quality_baseline_manager.constants")
_mem_mod = load_nk_script_module("memory_3tier_engine")
_engine_core = importlib.import_module("_internal.memory_3tier_engine.engine_core")
_handoff_mod = load_nk_script_module("nk_session_handoff")

_DOM04_SKILL_REFS: Dict[str, str] = {
    "NK-Security-Auditor": "references/mode_sast_audit.md",
    "NK-Oracle-Evaluator": "references/mode_oracle_gate.md",
    "NK-Dynamic-Sandbox-StressTester": "references/mode_dast_e2e.md",
    "NK-Bug-Diagnostic-Engine": "references/mode_rca_sbfl.md",
}


def _load_golden_eval_config() -> Dict[str, Any]:
    """Carica il file JSON di golden eval privilegiando eventuale override in .staging/."""
    stg_cfg = WORKSPACE_ROOT / ".staging" / "tests" / "evals" / "skill_golden_eval_set.json"
    prod_cfg = WORKSPACE_ROOT / "tests" / "evals" / "skill_golden_eval_set.json"
    cfg_path = stg_cfg if stg_cfg.is_file() else prod_cfg
    assert cfg_path.is_file(), f"Config golden eval mancante: {cfg_path}"
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def _resolve_overlay_skill_file(skill_rel_path: str) -> Path:
    """Risolve la SKILL.md in overlay (.staging/ prima di produzione)."""
    stg_cand = WORKSPACE_ROOT / ".staging" / skill_rel_path
    if stg_cand.is_file():
        return stg_cand
    prod_cand = WORKSPACE_ROOT / skill_rel_path
    assert prod_cand.is_file(), f"Skill file mancante: {skill_rel_path}"
    return prod_cand


def _resolve_overlay_skill_asset(skill_name: str, rel_subpath: str) -> Path:
    """Risolve un file ausiliario di skill in overlay (.staging/ prima di produzione)."""
    rel_path = f".agents/skills/{skill_name}/{rel_subpath}"
    stg_cand = WORKSPACE_ROOT / ".staging" / rel_path
    return stg_cand if stg_cand.is_file() else WORKSPACE_ROOT / rel_path


def _parse_frontmatter_tools_and_version(content: str) -> Dict[str, Any]:
    """Estrae version e lista tools dal frontmatter YAML senza dipendenze esterne."""
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return {"version": "", "tools": []}
    fm_lines: List[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        fm_lines.append(line)
    version, tools, in_tools_list = "", [], False
    for line in fm_lines:
        stripped = line.strip()
        if in_tools_list:
            if stripped.startswith("- "):
                tools.append(stripped[2:].strip().strip("\"'"))
                continue
            if stripped and not stripped.startswith("#"):
                in_tools_list = False
        m_ver = re.match(r"^version\s*:\s*['\"]?([^'\"]+)['\"]?\s*$", stripped)
        if m_ver:
            version = m_ver.group(1).strip()
            continue
        if stripped.startswith("tools:"):
            rhs = stripped.split(":", 1)[1].strip()
            if rhs.startswith("[") and rhs.endswith("]"):
                inner = rhs[1:-1].strip()
                if inner:
                    tools.extend(p.strip().strip("\"'") for p in inner.split(",") if p.strip())
            elif not rhs:
                in_tools_list = True
    return {"version": version, "tools": tools}


def _strip_frontmatter_and_code(content: str) -> str:
    """Rimuove frontmatter YAML, blocchi codice e backtick inline per check trattini spaziati."""
    text = re.sub(r"^---\s*\n.*?\n---\s*\n", "", content, count=1, flags=re.DOTALL)
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    return re.sub(r"`[^`\n]+`", "", text)


def _verify_single_skill_contract(skill_spec: Dict[str, Any], global_inv: Dict[str, Any]) -> None:
    skill_file = _resolve_overlay_skill_file(skill_spec["skill_path"])
    content = skill_file.read_text(encoding="utf-8")
    meta = _parse_frontmatter_tools_and_version(content)
    req_ver = str(global_inv["required_version_tag"])
    assert meta["version"] == req_ver, f"{skill_spec['name']}: version={meta['version']!r}, atteso {req_ver!r}"
    assert req_ver in content
    req_section = str(global_inv["required_section"])
    assert req_section in content, f"{skill_spec['name']}: sezione {req_section} assente"
    tools_set = set(meta["tools"])
    for req_tool in skill_spec.get("required_tools", []):
        assert req_tool in tools_set, f"{skill_spec['name']}: tool richiesto assente {req_tool}"
    for forb_tool in skill_spec.get("forbidden_tools", []):
        assert forb_tool not in tools_set, f"{skill_spec['name']}: tool vietato presente {forb_tool}"
    for substr in skill_spec.get("required_substrings", []):
        assert substr in content, f"{skill_spec['name']}: substring obbligatoria assente {substr!r}"
    if global_inv.get("forbid_spaced_dashes", True):
        prose = _strip_frontmatter_and_code(content)
        for dash in (" \u2014 ", " \u2013 "):
            assert dash not in prose, f"{skill_spec['name']}: rilevato trattino spaziato {dash!r}"
    max_words = int(global_inv.get("max_sentence_words", 20))
    ste_res = _tr_mod.verify_ste100_compliance(content, max_sentence_words=max_words)
    assert ste_res["passed"] is True, f"{skill_spec['name']}: violazioni STE100 {ste_res.get('violations')}"


def _verify_domain_shards_budget_and_modes() -> None:
    stg_shards = WORKSPACE_ROOT / ".staging" / "nk_genome" / "shards"
    prod_shards = WORKSPACE_ROOT / "nk_genome" / "shards"
    shards_dir = stg_shards if stg_shards.is_dir() else prod_shards
    valid_modes = {"mode_a", "mode_b", "mode_c", "mode_d"}
    for shard_file in sorted(shards_dir.glob("DOM-*.json")):
        assert shard_file.stat().st_size <= 4700, f"{shard_file.name} supera 4700B"
        data = json.loads(shard_file.read_text(encoding="utf-8"))
        table = data.get("intent_dispatch_table", {})
        if isinstance(table, dict) and "_routes" in table:
            for route in table["_routes"]:
                assert route[1] in valid_modes, f"{shard_file.name} mode invalido: {route}"
        elif isinstance(table, dict):
            for kw, val in table.items():
                mode_val = val[1] if isinstance(val, list) else val
                assert mode_val in valid_modes, f"{shard_file.name} {kw} mode invalido: {val}"


def _verify_dom04_skills_and_jit_refs(skill_specs: List[Dict[str, Any]]) -> None:
    spec_map = {spec["name"]: spec for spec in skill_specs}
    for skill_name, ref_rel in sorted(_DOM04_SKILL_REFS.items()):
        spec = spec_map[skill_name]
        assert spec.get("retry_caps") == [0, 0, 0], f"{skill_name}: retry_caps atteso [0, 0, 0]"
        sk_content = _resolve_overlay_skill_file(spec["skill_path"]).read_text(encoding="utf-8")
        assert len(sk_content.splitlines()) <= 40, f"{skill_name}: SKILL.md > 40 righe"
        assert "0 / 0 / 0" in sk_content, f"{skill_name}: cap retry '0 / 0 / 0' assente in SKILL.md"
        ref_file = _resolve_overlay_skill_asset(skill_name, ref_rel)
        assert ref_file.is_file(), f"{skill_name}: file JIT mancante {ref_rel}"
        ref_content = ref_file.read_text(encoding="utf-8")
        assert len(ref_content.splitlines()) <= 25, f"{skill_name}: {ref_rel} > 25 righe"
        prose = _strip_frontmatter_and_code(ref_content)
        for dash in (" \u2014 ", " \u2013 ", " - "):
            assert dash not in prose, f"{skill_name}/{ref_rel}: trattino spaziato {dash!r}"
        ste_res = _tr_mod.verify_ste100_compliance(ref_content, max_sentence_words=20)
        assert ste_res["passed"] is True, f"{skill_name}/{ref_rel}: {ste_res.get('violations')}"


def _verify_qbm_constants_contracts() -> None:
    assert len(_qbm_const.REQUIRED_RATCHET_KEYS) == 12
    assert _qbm_const.MIN_GOLDEN_TESTS_FLOOR == 93
    assert _qbm_const.GRID_GOLDEN_FLOOR == 35
    assert _qbm_const.MAX_TESTS_PER_GRID == 150
    assert _qbm_const.MAX_P0_TESTS == 30
    assert _qbm_const.MAX_TOTAL_TESTS_CEIL == 1050
    assert _qbm_const.resolve_effective_floors(None, {"grid_mode": True}) == (35, 55.0, 45.0, True)
    assert _qbm_const.resolve_effective_floors(None, {}) == (93, 85.0, 75.0, False)
    assert _qbm_const._is_hex_sha256("a" * 64) is True
    assert _qbm_const._is_hex_sha256("invalid") is False


def test_c068_qbm_nvme_benchmark_runner_coverage_and_skills(tmp_path: Path) -> None:
    """C-068: Verifica benchmark_runner su mini-workspace sintetico con coverage JSON e skill overlay."""
    ws = tmp_path / "mini_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "calc_mod.py").write_text(
        "def add_pos(a: int, b: int) -> int:\n    return a + b if a > 0 else b\n",
        encoding="utf-8",
    )
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_calc_mod.py").write_text(
        "from scripts.calc_mod import add_pos\n\n"
        "def test_add_pos() -> None:\n    assert add_pos(2, 3) == 5\n    assert add_pos(0, 4) == 4\n",
        encoding="utf-8",
    )
    for sk_dir in (ws / ".agents" / "skills" / "Alpha", ws / ".agents" / "skills" / "Old"):
        sk_dir.mkdir(parents=True)
        (sk_dir / "SKILL.md").write_text("---\nname: Test\n---\n", encoding="utf-8")
    stg_sk = ws / ".staging" / ".agents" / "skills" / "Beta"
    stg_sk.mkdir(parents=True)
    (stg_sk / "SKILL.md").write_text("---\nname: Beta\n---\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(
        json.dumps([".agents/skills/Old/SKILL.md"]), encoding="utf-8"
    )
    res = _bench_mod.measure_live_pytest_metrics(ws, with_coverage=True, include_staging=True)
    assert res["total_golden_tests"] == 1
    assert res["unit_tests_passed"] == 1
    assert res["pass_rate_pct"] == 100.0
    assert res["skills_audited"] == 2
    assert res["statement_coverage_pct"] == 100.0
    assert res["true_branch_coverage_pct"] == 100.0
    cov_sample = tmp_path / "cov_sample.json"
    cov_sample.write_text(
        json.dumps({"totals": {"num_statements": 10, "covered_lines": 9, "num_branches": 4, "covered_branches": 3, "percent_covered": 85.71}}),
        encoding="utf-8",
    )
    extracted = _bench_mod._extract_coverage_totals(cov_sample)
    assert extracted["statement_coverage_pct"] == 90.0
    assert extracted["true_branch_coverage_pct"] == 75.0
    assert _bench_mod._extract_coverage_totals(tmp_path / "missing_cov.json") == {}


def test_skill_evals_golden_set_and_contracts() -> None:
    """C-069: Preserva tutte le verifiche Zero-Mock di skill_golden_eval_set.json e contratti QBM constants."""
    eval_cfg = _load_golden_eval_config()
    global_inv = eval_cfg["global_invariants"]
    skill_specs: List[Dict[str, Any]] = list(eval_cfg.get("skills", []))
    assert len(skill_specs) == 11
    names = {s["name"] for s in skill_specs}
    assert "NK-Orchestrator" in names and "NK-Oracle-Evaluator" in names
    for skill_spec in skill_specs:
        _verify_single_skill_contract(skill_spec, global_inv)
    _verify_domain_shards_budget_and_modes()
    _verify_dom04_skills_and_jit_refs(skill_specs)
    _verify_qbm_constants_contracts()


def test_c070_e2e_memory_handoff_v2_and_qbm_cross_session(tmp_path: Path) -> None:
    """C-070: Verifica coerenza end-to-end tra Memory 3-Tier, Handoff V2 e QBM tra due sessioni."""
    ws = tmp_path / "e2e_ws"
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# Notes\n## [5.0.0-GRID7] E2E\n- Cross-session\n", encoding="utf-8")
    mem_dir = ws / "nk_tracking" / "memory_3tier"
    eng1 = _engine_core.ThreeTierMemoryEngine(
        base_dir=mem_dir, sliding_window_max=2, cache_dir=tmp_path / "c1", profile="generation"
    )
    eng1.append_episode(_mem_mod.MemoryEpisode(episode_id="ep1", domain="DEVX", title="Cold archive retention", content="Archive old decisions safely", tags=["cold"]))
    eng1.append_episode(_mem_mod.MemoryEpisode(episode_id="ep2", domain="DEVX", title="Active rule two", content="Keep sliding window lean", tags=["t2"]))
    eng1.append_episode(_mem_mod.MemoryEpisode(episode_id="ep3", domain="DEVX", title="Active rule three", content="Verify handoff envelope sha", tags=["ho"]))
    cap1 = eng1.sync_tier1_capsule(profile="generation")
    b_path = ws / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(
        str(b_path),
        {
            "total_golden_tests": 98, "unit_tests_total": 98, "unit_tests_passed": 98,
            "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0,
            "pytest_duration_s": 3.5, "statement_coverage_pct": 91.0, "true_branch_coverage_pct": 81.0,
            "combined_coverage_pct": 91.0, "sast_critical_violations": 0,
        },
    )
    cp = _handoff_mod.record_fsm_checkpoint(
        turn=4, gate_status="PASS", milestone_id="NK-GEN-5.0.0", root=ws, conversation_id="cid_e2e_70"
    )
    ho = _handoff_mod.serialize_handoff_v2(
        ws, ws, mode="ACTIVE_CONTINUATION", ecosystem_scan=False,
        conversation_id="cid_e2e_70", prompt_text="Verify cross-session E2E",
    )
    eng2 = _engine_core.ThreeTierMemoryEngine(
        base_dir=mem_dir, sliding_window_max=2, cache_dir=tmp_path / "c2", profile="generation"
    )
    hits = eng2.recall_hybrid("DEVX", "cold archive retention", top_k=2)
    resumed = _handoff_mod.resume_from_anchor(root=ws, conversation_id="cid_e2e_70")
    saved_metrics = {k: v["value"] for k, v in json.loads(b_path.read_text(encoding="utf-8"))["metrics"].items()}
    qbm_chk = _qbm_mod.check_baseline_compliance(str(b_path), saved_metrics)
    assert cap1["token_cap"] == 1200
    assert len(eng2.get_tier2_episodes("DEVX")) == 2
    assert len(eng2.get_tier3_episodes("DEVX")) == 1
    assert any(e.episode_id == "ep1" for e, _ in hits)
    assert cp["passed"] is True
    assert ho["envelope"]["baseline_tests"] == 98
    assert resumed["status"] == "RESUMED"
    assert resumed["turn"] == 4
    assert qbm_chk["verdict"] == "PASS"
