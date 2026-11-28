# -*- coding: utf-8 -*-
"""
Suite Integration Grid-7 G6 (C-068..C-070): QBM Benchmark Runner, Skill Golden Evals e E2E Cross-Session.
Modulo: tests/test_g6_integration.py.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from conftest import WORKSPACE_ROOT, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g6]

_tr_mod = load_nk_script_module("nk_transcript_tools")
_qbm_mod = load_nk_script_module("quality_baseline_manager")
_bench_mod = importlib.import_module("_internal.quality_baseline_manager.benchmark_runner")
_qbm_bench = _bench_mod
_qbm_const = importlib.import_module("_internal.quality_baseline_manager.constants")
_qbm_cli = importlib.import_module("_internal.quality_baseline_manager.cli")
_mem_mod = load_nk_script_module("memory_3tier_engine")
_engine_core = importlib.import_module("_internal.memory_3tier_engine.engine_core")
_mem_core = _engine_core
_sqlite_store = importlib.import_module("_internal.memory_3tier_engine.sqlite_store")
_search_mod = importlib.import_module("_internal.memory_3tier_engine.search_bm25_dense")
_tier1_mod = importlib.import_module("_internal.memory_3tier_engine.tier1_capsule")
from _internal.memory_3tier_engine import cli as _mem_cli, models as _mem_models  # noqa: E402
_handoff_mod = load_nk_script_module("nk_session_handoff")
from _internal.nk_session_handoff import (  # noqa: E402
    cli as _handoff_cli,
    session_state as _sh_state,
    transcript_cursor as _tr_cursor,
)

_DOM04_SKILL_REFS: Dict[str, str] = {
    "NK-Security-Auditor": "references/mode_sast_audit.md",
    "NK-Oracle-Evaluator": "references/mode_oracle_gate.md",
    "NK-Dynamic-Sandbox-StressTester": "references/mode_dast_e2e.md",
    "NK-Bug-Diagnostic-Engine": "references/mode_rca_sbfl.md",
}


def _make_qbm_12_metrics(
    tests: int = 100, comb: float = 90.0, stmt: float = 90.0, branch: float = 80.0
) -> Dict[str, Any]:
    """Costruisce il payload canonico a 12 chiavi per Quality Baseline Manager."""
    return {
        "total_golden_tests": tests,
        "unit_tests_total": tests,
        "unit_tests_passed": tests,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "pytest_duration_s": 4.2,
        "statement_coverage_pct": stmt,
        "true_branch_coverage_pct": branch,
        "combined_coverage_pct": comb,
        "sast_critical_violations": 0,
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


@pytest.mark.integration
def test_c067_qbm_cli_parser_and_signature_helpers(tmp_path: Path) -> None:
    def _dummy_measure(workspace_root=None, with_coverage=False, lane_id=None):
        return {"ok": lane_id}

    p = _qbm_cli._build_cli_parser()
    args = p.parse_args(["check", "--file", str(tmp_path / "b.json"), "--live", "--json"])
    assert args.action == "check"
    assert args.live_flag is True
    assert _qbm_cli._should_include_staging(args, "check") is True
    assert "lane_id" in _qbm_cli._accepted_measure_params(_dummy_measure)[0]
    assert _qbm_cli._call_measure_live(_dummy_measure, tmp_path, False, lane_id="L1")["ok"] == "L1"


@pytest.mark.integration
def test_c067_qbm_cli_check_and_update_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    mj = json.dumps(_make_qbm_12_metrics(105, 91.0, 91.0, 81.0))
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "check", "--file", str(bp), "--metrics", mj, "--json"])
    rc1 = _qbm_cli.main()
    out1 = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "update", "--file", str(bp), "--metrics", mj, "--reason", "test", "--json"])
    rc2 = _qbm_cli.main()
    out2 = json.loads(capsys.readouterr().out)
    assert rc1 == 0
    assert out1["verdict"] == "PASS"
    assert rc2 == 0
    assert out2["status"] == "UPDATED"


@pytest.mark.integration
def test_c067_qbm_cli_recalibrate_live_stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    monkeypatch.setattr(_qbm_mod, "measure_live_pytest_metrics", lambda *_a, **_kw: _make_qbm_12_metrics(105, 91.0, 91.0, 81.0))
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "recalibrate", "--file", str(bp), "--live", "--reason", "live", "--json"])
    rc = _qbm_cli.main()
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["status"] == "UPDATED"


@pytest.mark.integration
def test_c061_mem_models_domain_backups_and_tokens(tmp_path: Path) -> None:
    assert _mem_models.resolve_domain("OPS") == "01_Bug_Diagnostics"
    assert _mem_models.estimate_tokens("hello world test") >= 1
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("new", encoding="utf-8")
    _mem_models.win32_atomic_replace(src, dst)
    assert dst.read_text(encoding="utf-8") == "new"
    bdir = tmp_path / "bkps"
    _mem_models.rotate_circular_backups(dst, depth=2, backup_dir=bdir)
    assert (bdir / "dst.txt.bak_1").is_file()
    ep = _mem_models.MemoryEpisode(episode_id="e1", domain="OPS", title="T", content="C")
    assert ep.episode_id == "e1"


@pytest.mark.integration
def test_c061_mem_models_facade_sync_and_2pc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "memory_3tier_engine", _mem_mod)
    assert _mem_mod.ThreeTierMemoryEngine is not None
    assert _mem_models._facade_attr("ThreeTierMemoryEngine", None) is not None
    orig = _mem_models._facade_attr("MAX_BACKUP_DEPTH", 2)
    _mem_models._sync_facade_attr("MAX_BACKUP_DEPTH", orig)
    assert len(list(_mem_models._iter_facades())) >= 1


@pytest.mark.integration
def test_c061_mem_sqlite_and_tier1_edge_paths(tmp_path: Path) -> None:
    assert _sqlite_store.read_cold_archive_impl(tmp_path / "no_file.gz") == []
    t1 = _tier1_mod.Tier1CoreMemory(token_cap=20, profile="standard")
    t1.set_item("ARCH", "k1", "value one two", priority=5)
    assert t1.get_token_usage("ARCH") > 0
    bm25 = _search_mod.PureBM25(["alpha beta", "gamma delta"])
    assert len(bm25.score("alpha")) == 2
    assert _search_mod.DenseEmbedder.cosine_similarity([], []) == 0.0


@pytest.mark.integration
def test_c061_mem_cli_json_append_sync_consolidate_recall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-061] Copre i percorsi CLI JSON (--append, --tier1-sync, --consolidate, --recall, default) di memory_3tier_engine.cli."""
    base = tmp_path / "mem_cli_j"
    cap_out = tmp_path / "cap.json"
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--append", "--domain", "ARCH", "--title", "Pattern A", "--content", "alpha beta gamma", "--tags", "t1,t2", "--profile", "generation", "--output", str(cap_out), "--json"])
    assert _mem_cli.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "APPENDED"
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--tier1-sync", "--output", str(cap_out), "--json"])
    assert _mem_cli.main() == 0
    assert json.loads(capsys.readouterr().out)["token_cap"] > 0
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--consolidate", "--domain", "ARCH", "--threshold", "0.9", "--json"])
    assert _mem_cli.main() == 0
    assert "merged_count" in json.loads(capsys.readouterr().out)
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--recall", "--domain", "ARCH", "--query", "alpha", "--json"])
    assert _mem_cli.main() == 0
    assert len(json.loads(capsys.readouterr().out)["results"]) >= 1
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--output", str(cap_out), "--json"])
    assert _mem_cli.main() == 0
    assert "token_cap" in json.loads(capsys.readouterr().out)


@pytest.mark.integration
def test_c061_mem_cli_plain_text_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-061] Copre i percorsi CLI testuali (non-JSON) di memory_3tier_engine.cli."""
    base = tmp_path / "mem_cli_txt"
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--append", "--domain", "OPS", "--title", "Fix B", "--content", "delta epsilon"])
    assert _mem_cli.main() == 0
    assert "Episodio salvato" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--tier1-sync"])
    assert _mem_cli.main() == 0
    assert "sincronizzato" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--consolidate"])
    assert _mem_cli.main() == 0
    assert "Consolidamento completato" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base), "--recall", "--domain", "OPS", "--query", "delta"])
    assert _mem_cli.main() == 0
    assert "Fix B" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", "--base-dir", str(base)])
    assert _mem_cli.main() == 0
    assert "Ready" in capsys.readouterr().out


@pytest.mark.integration
def test_c061_mem_models_backup_mutex_and_atomic_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-061] Copre resolve_domain error, _resolve_external_backup_dir e fallback win32_atomic_replace in models.py."""
    with pytest.raises(ValueError, match="unknown domain"):
        _mem_models.resolve_domain("UNKNOWN_DOM")
    trk_file = tmp_path / "nk_tracking" / "sub" / "item.json"
    assert _mem_models._resolve_external_backup_dir(tmp_path / "plain.json") is None
    assert "ws_" in str(_mem_models._resolve_external_backup_dir(trk_file))
    monkeypatch.setenv("NK_MEMORY_BACKUP_DIR", str(tmp_path / "custom_bkp"))
    assert str(tmp_path / "custom_bkp") in str(_mem_models._resolve_external_backup_dir(trk_file))
    _mem_models.rotate_circular_backups(tmp_path / "missing_file.txt")
    monkeypatch.setattr(_mem_models, "_win32_2pc_atomic_replace", None)
    monkeypatch.setattr(_mem_models, "_Win32NamedMutex", None)
    with _mem_models._acquire_memory_file_mutex(tmp_path / "m.txt"):
        src, dst = tmp_path / "s.txt", tmp_path / "d.txt"
        src.write_text("payload", encoding="utf-8")
        _mem_models.win32_atomic_replace(src, dst)
    assert dst.read_text(encoding="utf-8") == "payload"


@pytest.mark.integration
def test_c062_mem_engine_core_adaptive_recall_and_trigrams(tmp_path: Path) -> None:
    """[C-062] Copre recall_hybrid adattivo, _char_trigram_cosine e validazione threshold in engine_core."""
    eng = _mem_core.ThreeTierMemoryEngine(base_dir=tmp_path / "mem_ec")
    assert eng.recall_hybrid("ARCH", "   ") == []
    assert eng.recall_hybrid("ARCH", "?!.") == []
    assert eng.recall_hybrid("ARCH", "missing_topic") == []
    eng.append_episode(_mem_models.MemoryEpisode(episode_id="e1", domain="ARCH", title="Alpha", content="one", tags=["tagx", "tagy"]))
    hits = eng.recall_hybrid("ARCH", "alpha zebra kappa omega", adaptive=True)
    assert len(hits) == 1 and eng.recall_hybrid("ARCH", "nomatchword") == []
    assert eng._char_trigram_cosine("", "abc") == 0.0
    assert eng._char_trigram_cosine("abc", "abc") == 1.0
    assert 0.0 <= eng._char_trigram_cosine("alpha", "alpine") <= 1.0
    with pytest.raises(ValueError):
        _mem_core.consolidate_similar_episodes(threshold=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        _mem_core.consolidate_similar_episodes(threshold=1.5)


@pytest.mark.integration
def test_c070_mem_engine_core_root_helpers_and_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-070] Copre sync_tier1_capsule e consolidate_similar_episodes helper di modulo in engine_core."""
    monkeypatch.setenv("NK_MODEL_PROFILE", "generation")
    r1 = tmp_path / "r1"
    (r1 / "01_Bug_Diagnostics").mkdir(parents=True)
    assert _mem_core.consolidate_similar_episodes(root=r1)["merged_count"] == 0
    r2 = tmp_path / "r2"
    (r2 / "nk_tracking" / "memory_3tier").mkdir(parents=True)
    assert _mem_core.consolidate_similar_episodes(root=r2)["merged_count"] == 0
    cap = _mem_core.sync_tier1_capsule(base_dir=r2 / "nk_tracking" / "memory_3tier")
    assert cap["token_cap"] >= 350


@pytest.mark.integration
def test_c063_transcript_cursor_format_ts_and_eval_line() -> None:
    """[C-063] Copre _format_safe_capsule_lines, _format_scalar_ts e _eval_transcript_line_full in transcript_cursor."""
    long_raw = "x" * 220
    long_c = json.dumps({"source": "USER", "content": "a" * 180, "created_at": 1700000000})
    formatted = _tr_cursor._format_safe_capsule_lines(["", long_raw, long_c, "short_line"], max_chars=500)
    assert "raw_excerpt" in formatted
    assert "short_line" in formatted
    assert "..." in formatted
    assert _tr_cursor._format_scalar_ts(None) == ""
    assert _tr_cursor._format_scalar_ts(True) == ""
    assert "T" in _tr_cursor._format_scalar_ts(1700000000_000_000_000)
    assert "T" in _tr_cursor._format_scalar_ts(1700000000_000)
    assert _tr_cursor._format_scalar_ts("2026-01-01T00:00:00Z") == "2026-01-01T00:00:00Z"
    s_txt, cp, tok, uts = _tr_cursor._eval_transcript_line_full(long_c.encode("utf-8"))
    assert bool(s_txt) is True
    assert (cp, tok, "T" in uts) == (False, None, True)


@pytest.mark.integration
def test_c063_transcript_cursor_incremental_resume_and_compaction(tmp_path: Path) -> None:
    """[C-063] Copre ripresa incrementale can_resume, committed_part, pending_part e checkpoint in transcript_cursor."""
    tp = tmp_path / "tr_resume.jsonl"
    assert _tr_cursor._scan_transcript_core(str(tp))[0] == 0
    tp.write_text("", encoding="utf-8")
    assert _tr_cursor._scan_transcript_core(str(tp))[2] == "{}"
    r1 = json.dumps({"role": "user", "content": "hi", "ts": 1700000001, "total_tokens": 120})
    r2 = json.dumps({"role": "assistant", "content": "ok"})
    tp.write_bytes((r1 + "\n" + r2).encode("utf-8"))
    res1 = _tr_cursor._scan_transcript_core(str(tp))
    assert res1[0] == 2 and res1[3] == 120
    assert _tr_cursor._scan_transcript_core(str(tp)) == res1
    cp_row = json.dumps({"type": "CHECKPOINT", "source": "SYSTEM", "compacted": True, "total_tokens": 50})
    tp.write_bytes((r1 + "\n" + r2 + "\n" + cp_row + "\n" + r2).encode("utf-8"))
    res2 = _tr_cursor._scan_transcript_core(str(tp))
    assert res2[0] == 2 and res2[4] >= 1


@pytest.mark.integration
def test_c063_session_state_baseline_and_prune(tmp_path: Path) -> None:
    """[C-063] Copre _extract_baseline_pair, _read_baseline_*, prune_session_tracking_dirs e _has_dirty_staging_inprocess."""
    assert _sh_state._extract_baseline_pair({}) == (None, 100.0)
    assert _sh_state._extract_baseline_pair({"metrics": {"unit_tests_total": 42, "unit_tests_pass_pct": 99.5}}) == (42, 99.5)
    assert _sh_state._extract_baseline_pair({"total_tests": 15, "pass_rate": 95.0}) == (15, 95.0)
    ws = tmp_path / "ws_ss"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    assert _sh_state._has_dirty_staging_inprocess(ws) is False
    (ws / ".staging" / "scripts" / "x.py").write_text("X=1\n", encoding="utf-8")
    assert _sh_state._has_dirty_staging_inprocess(ws) is True
    sess_root = ws / "nk_tracking" / "sessions"
    for i in range(4):
        d = sess_root / f"cid_{i:02d}"
        d.mkdir(parents=True)
        (d / "a.txt").write_text("1", encoding="utf-8")
    assert _sh_state.prune_session_tracking_dirs(ws, max_sessions=0) == []
    removed = _sh_state.prune_session_tracking_dirs(ws, active_conversation_id="cid_00", max_sessions=2)
    assert len(removed) >= 1 and (sess_root / "cid_00").is_dir()


@pytest.mark.integration
def test_c063_session_state_sha_memo_and_baseline_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-063] Copre _compute_workspace_state_sha256 (>=16 file memo), _read_fastguard_session_start_ns e resolve_baseline_verification_source."""
    assert len(_sh_state._compute_workspace_state_sha256(tmp_path / "missing_ws")) == 64
    ws = tmp_path / "ws_sha"
    ws.mkdir()
    for i in range(18):
        (ws / f"f{i}.txt").write_text(f"val_{i}", encoding="utf-8")
    h1 = _sh_state._compute_workspace_state_sha256(ws)
    assert h1 == _sh_state._compute_workspace_state_sha256(ws)
    assert _sh_state.resolve_baseline_verification_source(ws, "auto")[3] == "FALLBACK_UNVERIFIED"

    hooks_d = tmp_path / "hooks_d"
    hooks_d.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    cid = "11111111-2222-3333-4444-555555555555"
    (hooks_d / f"fastguard_{cid}.json").write_text(json.dumps({"session_start_ns": 100}), encoding="utf-8")
    assert _sh_state._read_fastguard_session_start_ns(ws, cid) == 100
    (ws / "nk_tracking" / "sessions" / cid).mkdir(parents=True)
    (ws / "nk_tracking" / "sessions" / cid / "pytest_iso_last.json").write_text(
        json.dumps({"exit_code": 0, "passed": 12, "failed": 0, "errors": 0, "success": True}), encoding="utf-8"
    )
    assert _sh_state.resolve_baseline_verification_source(ws, cid)[:3] == (12, 100.0, True)


@pytest.mark.integration
def test_c070_handoff_cli_serialize_and_checkpoint_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-070] Copre _run_serialize_mode, --checkpoint-turn dry-run/err e --resume-from-anchor in nk_session_handoff.cli."""
    ws = tmp_path / "ws_hcli"
    (ws / "nk_tracking").mkdir(parents=True)
    out_d = ws / "out_h"
    assert _handoff_cli.main(["--serialize", "--root", str(ws), "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["lint_result"]["passed"] is True
    assert _handoff_cli.main(["--serialize", "--root", str(ws), "--output-dir", str(out_d), "--persist-brief-id", "IB-20261128-TEST01", "--prompt-text", "Test brief.", "--json"]) == 0
    capsys.readouterr()
    assert (out_d / "session_handoff_latest.json").is_file()
    assert _handoff_cli.main(["--root", str(ws), "--checkpoint-turn", "2", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["turn"] == 2
    assert _handoff_cli.main(["--root", str(ws), "--turn", "bad"]) == 2
    capsys.readouterr()
    assert _handoff_cli.main(["--root", str(ws), "--resume-from-anchor"]) in (0, 1)
    capsys.readouterr()


@pytest.mark.integration
def test_c070_handoff_cli_auto_checkpoint_and_active_context(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-070] Copre --auto-checkpoint --dry-run, --generate-active-context e scrittura default in nk_session_handoff.cli."""
    ws = tmp_path / "ws_hauto"
    (ws / "nk_tracking").mkdir(parents=True)
    assert _handoff_cli.main(["--root", str(ws), "--auto-checkpoint", "--turn", "2", "--dry-run"]) == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["status"] == "DRY_RUN" and "active_context" in dry_out
    assert _handoff_cli.main(["--root", str(ws), "--generate-active-context", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True
    out_d = ws / "out_def"
    assert _handoff_cli.main(["--root", str(ws), "--output-dir", str(out_d), "--compile-state-handoff"]) == 0
    assert "Template 12" in capsys.readouterr().out or (out_d / "next_session_prompt.md").is_file()


@pytest.mark.integration
def test_c068_qbm_benchmark_runner_collect_and_counts(tmp_path: Path) -> None:
    """[C-068] Copre _load_deleted_rel, _collect_overlay_tests, _measure_live_sast_violations e _format_qbm_live_result."""
    ws = tmp_path / "ws_qbm_b"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / "scripts" / "del.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text('{"deleted_files": ["scripts/del.py"]}', encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.py").write_text("Y = 2\n", encoding="utf-8")
    (ws / ".staging" / "tests" / "test_ok.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")

    deleted = _qbm_bench._load_deleted_rel(ws / ".staging" / ".deleted_files.json")
    assert "scripts/del.py" in deleted and _qbm_bench._load_deleted_rel(ws / "no.json") == set()
    assert "test_ok.py" in _qbm_bench._collect_overlay_tests(ws, deleted)
    assert _qbm_bench._measure_live_sast_violations(ws, deleted) == 0
    j_xml = tmp_path / "junit.xml"
    j_xml.write_text('<testsuites time="1.234"></testsuites>', encoding="utf-8")
    assert _qbm_bench._extract_junit_wall_s(j_xml, 5.0) == 1.23
    fmt = _qbm_bench._format_qbm_live_result({"passed": 5, "xfailed": 1, "deselected": 2}, {"true_branch_coverage_pct": 85.0}, 1.2, 0, 11, 0)
    assert fmt["tests_xfailed"] == 1 and fmt["tests_deselected"] == 2 and fmt["skills_audited"] == 11


@pytest.mark.integration
def test_c068_qbm_benchmark_runner_inprocess_measure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-068] Copre _prepare_qbm_targets, _strip_mirror_staging_for_prod e measure_live_pytest_metrics in-process."""
    ws = tmp_path / "ws_qbm_m"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / ".staging" / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")

    class _FakeRun:
        DEVNULL = -1

        @staticmethod
        def run(*_a: Any, **_kw: Any) -> Any:
            return type("P", (), {"returncode": 0, "stdout": "4 passed in 0.12s", "stderr": ""})()

    monkeypatch.setattr(_qbm_bench, "is_temp_workspace", lambda _p: True)
    monkeypatch.setattr(_qbm_bench, "subprocess", _FakeRun)
    monkeypatch.setattr(_qbm_mod, "subprocess", _FakeRun)
    res = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=False, include_staging=False)
    assert res["unit_tests_passed"] == 4 and res["pass_rate_pct"] == 100.0
    mir = tmp_path / "mir"
    (mir / ".staging" / "x").mkdir(parents=True)
    _qbm_bench._strip_mirror_staging_for_prod(mir)
    assert (mir / ".staging" / ".gitkeep").is_file()


@pytest.mark.integration
def test_c069_qbm_constants_oracle_lock_coherence(tmp_path: Path) -> None:
    """[C-069] Copre tutti i rami fail-closed di _verify_oracle_lock_coherence in quality_baseline_manager.constants."""
    ws = tmp_path / "ws_lock"
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("# A\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    bl = ws / "nk_tracking" / "quality_baseline.json"
    bl.write_text("{}", encoding="utf-8")
    assert "mancante" in _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["message"]

    lk = ws / "nk_tracking" / "oracle_lock.json"
    lk.write_text("[]", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "INVALID_ROOT"
    lk.write_text("{}", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "EMPTY"

    tf = ws / "tests" / "test_x.py"
    tf.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    sha_ok = hashlib.sha256(b"def test_x():\n    assert True\n").hexdigest()
    lk.write_text(json.dumps({"target": str(ws / "tests"), "files": {"test_x.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    assert "Mismatch SHA-256" in _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["message"]
    lk.write_text(json.dumps({"target": str(ws / "tests"), "files": {"test_x.py": sha_ok}, "combined_sha256": "0" * 64}), encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["message"].startswith("Mismatch combined")
    lk.write_text("{bad", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["current_value"].startswith("ERROR:")
