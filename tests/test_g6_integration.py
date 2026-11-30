# -*- coding: utf-8 -*-
"""
Suite Integration Grid-7 G6 (C-068..C-070): QBM Benchmark Runner, Skill Golden Evals e E2E Cross-Session.
Modulo: tests/test_g6_integration.py.
"""

from __future__ import annotations

import gzip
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
    assert _qbm_const.resolve_effective_floors(None, {"grid_mode": True}) == (93, 85.0, 75.0, False)
    assert _qbm_const.resolve_effective_floors(str(WORKSPACE_ROOT / "nk_tracking" / "quality_baseline.json"), {}) == (35, 55.0, 45.0, True)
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
    with _engine_core.ThreeTierMemoryEngine(
        base_dir=mem_dir, sliding_window_max=2, cache_dir=tmp_path / "c1", profile="generation"
    ) as eng1:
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
    with _engine_core.ThreeTierMemoryEngine(
        base_dir=mem_dir, sliding_window_max=2, cache_dir=tmp_path / "c2", profile="generation"
    ) as eng2:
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
    assert _qbm_cli._should_include_staging(args, "check") is False
    args_stg = p.parse_args(["check", "--file", str(tmp_path / "b.json"), "--live", "--overlay-staging", "--governance-token", "tok_cli", "--json"])
    qbm_cli_checks = [
        _qbm_cli._should_include_staging(args_stg, "check"),
        "lane_id" in _qbm_cli._accepted_measure_params(_dummy_measure)[0],
        _qbm_cli._call_measure_live(_dummy_measure, tmp_path, False, lane_id="L1")["ok"],
        _qbm_cli._call_measure_live(lambda ws=None, with_coverage=False: {"ok": "nolane"}, tmp_path, False, lane_id="L1")["ok"],
        _qbm_cli._resolve_gov_token(args_stg),
        _qbm_cli._live_recal_failed({"failed_tests": 0, "pass_rate_pct": 100.0}, True),
        _qbm_cli._live_recal_failed({"failed_tests": 0, "pass_rate_pct": 100.0}, False),
    ]
    assert qbm_cli_checks == [True, True, "L1", "nolane", "tok_cli", True, False]


@pytest.mark.integration
def test_c067_qbm_cli_check_update_and_recalibrate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    mj = json.dumps(_make_qbm_12_metrics(105, 91.0, 91.0, 81.0))
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "check", "--file", str(bp), "--metrics", mj, "--json"])
    rc1 = _qbm_cli.main()
    out1 = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "update", "--file", str(bp), "--metrics", mj, "--reason", "test", "--json"])
    rc2 = _qbm_cli.main()
    out2 = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(_qbm_mod, "measure_live_pytest_metrics", lambda *_a, **_kw: _make_qbm_12_metrics(105, 91.0, 91.0, 81.0))
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "recalibrate", "--file", str(bp), "--live", "--reason", "live", "--json"])
    rc3 = _qbm_cli.main()
    out3 = json.loads(capsys.readouterr().out)
    assert (rc1, out1["verdict"], rc2, out2["status"], rc3, out3["status"]) == (0, "PASS", 0, "UPDATED", 0, "UPDATED")

    bad_argvs = (
        ["unknown_cmd"],
        ["--check-only", "--update", "{}"],
        ["check", "--allow-ratchet-down", "--metrics", mj],
        ["check", "--file", str(bp), "--metrics", '{"x": NaN}'],
        ["check", "--file", str(bp)],
    )
    for av in bad_argvs:
        monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", *av])
        assert _qbm_cli.main() == 1
        capsys.readouterr()

    monkeypatch.setattr(_qbm_mod, "measure_live_pytest_metrics", lambda *_a, **_kw: {"unit_tests_passed": 5, "unit_tests_total": 10, "failed_tests": 1, "pass_rate_pct": 50.0})
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "recalibrate", "--file", str(bp), "--live", "--with-coverage"])
    assert _qbm_cli.main() == 1
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "check", "--file", str(bp), "--live", "--with-coverage"])
    assert _qbm_cli.main() == 1
    capsys.readouterr()


@pytest.mark.integration
def test_c061_mem_models_backups_facade_and_mutex_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-061] Copre models: resolve_domain, atomic replace, circular backups, external backup dir, mutex fallback e facade."""
    assert (_mem_models.resolve_domain("OPS"), _mem_models.estimate_tokens("hello world test") >= 1) == ("01_Bug_Diagnostics", True)
    assert _mem_models.MemoryEpisode(episode_id="e1", domain="OPS", title="T", content="C").episode_id == "e1"
    with pytest.raises(ValueError, match="unknown domain"):
        _mem_models.resolve_domain("UNKNOWN_DOM")

    src, dst, bdir = tmp_path / "src.txt", tmp_path / "dst.txt", tmp_path / "bkps"
    src.write_text("new", encoding="utf-8")
    _mem_models.win32_atomic_replace(src, dst)
    _mem_models.rotate_circular_backups(dst, depth=2, backup_dir=bdir)
    _mem_models.rotate_circular_backups(tmp_path / "missing_file.txt")
    assert dst.read_text(encoding="utf-8") == "new" and (bdir / "dst.txt.bak_1").is_file()

    trk_file = tmp_path / "nk_tracking" / "sub" / "item.json"
    assert _mem_models._resolve_external_backup_dir(tmp_path / "plain.json") is None
    assert "ws_" in str(_mem_models._resolve_external_backup_dir(trk_file))
    monkeypatch.setenv("NK_MEMORY_BACKUP_DIR", str(tmp_path / "custom_bkp"))
    assert str(tmp_path / "custom_bkp") in str(_mem_models._resolve_external_backup_dir(trk_file))

    monkeypatch.setattr(_mem_models, "_win32_2pc_atomic_replace", None)
    monkeypatch.setattr(_mem_models, "_Win32NamedMutex", None)
    with _mem_models._acquire_memory_file_mutex(tmp_path / "m.txt"):
        s2, d2 = tmp_path / "s.txt", tmp_path / "d.txt"
        s2.write_text("payload", encoding="utf-8")
        _mem_models.win32_atomic_replace(s2, d2)
    assert d2.read_text(encoding="utf-8") == "payload"

    monkeypatch.setitem(sys.modules, "memory_3tier_engine", _mem_mod)
    orig = _mem_models._facade_attr("MAX_BACKUP_DEPTH", 2)
    _mem_models._sync_facade_attr("MAX_BACKUP_DEPTH", orig)
    assert _mem_mod.ThreeTierMemoryEngine is not None and _mem_models._facade_attr("ThreeTierMemoryEngine", None) is not None
    assert len(list(_mem_models._iter_facades())) >= 1


@pytest.mark.integration
def test_c061_mem_cli_json_and_plain_text_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-061] Copre i percorsi CLI JSON e testuali (--append, --tier1-sync, --consolidate, --recall, default) di memory_3tier_engine.cli."""
    base_j, cap_out = tmp_path / "mem_cli_j", tmp_path / "cap.json"
    for argv, key, expected in (
        (["--base-dir", str(base_j), "--append", "--domain", "ARCH", "--title", "Pattern A", "--content", "alpha beta gamma", "--tags", "t1,t2", "--profile", "generation", "--output", str(cap_out), "--json"], "status", "APPENDED"),
        (["--base-dir", str(base_j), "--tier1-sync", "--output", str(cap_out), "--json"], "token_cap", True),
        (["--base-dir", str(base_j), "--consolidate", "--domain", "ARCH", "--threshold", "0.9", "--json"], "merged_count", True),
        (["--base-dir", str(base_j), "--recall", "--domain", "ARCH", "--query", "alpha", "--json"], "results", True),
        (["--base-dir", str(base_j), "--output", str(cap_out), "--json"], "token_cap", True),
    ):
        monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", *argv])
        assert _mem_cli.main() == 0
        parsed = json.loads(capsys.readouterr().out)
        assert (parsed[key] == expected) if isinstance(expected, str) else (key in parsed)

    base_t = tmp_path / "mem_cli_txt"
    for argv, substr in (
        (["--base-dir", str(base_t), "--append", "--domain", "OPS", "--title", "Fix B", "--content", "delta epsilon"], "Episodio salvato"),
        (["--base-dir", str(base_t), "--tier1-sync"], "sincronizzato"),
        (["--base-dir", str(base_t), "--consolidate"], "Consolidamento completato"),
        (["--base-dir", str(base_t), "--recall", "--domain", "OPS", "--query", "delta"], "Fix B"),
        (["--base-dir", str(base_t)], "Ready"),
    ):
        monkeypatch.setattr(sys, "argv", ["memory_3tier_engine.py", *argv])
        assert _mem_cli.main() == 0
        assert substr in capsys.readouterr().out


@pytest.mark.integration
def test_c062_mem_engine_core_adaptive_recall_and_sqlite_edges(tmp_path: Path) -> None:
    """[C-062] Copre recall_hybrid adattivo, _char_trigram_cosine, validazione threshold e edge sqlite/tier1."""
    assert _sqlite_store.read_cold_archive_impl(tmp_path / "no_file.gz") == []
    t1 = _tier1_mod.Tier1CoreMemory(token_cap=20, profile="standard")
    t1.set_item("ARCH", "k1", "value one two", priority=5)
    assert t1.get_token_usage("ARCH") > 0
    assert len(_search_mod.PureBM25(["alpha beta", "gamma delta"]).score("alpha")) == 2
    assert _search_mod.DenseEmbedder.cosine_similarity([], []) == 0.0

    eng = _mem_core.ThreeTierMemoryEngine(base_dir=tmp_path / "mem_ec", cache_dir=tmp_path / "mem_ec_c", sliding_window_max=1)
    eng.append_episode(_mem_models.MemoryEpisode(episode_id="e1", domain="ARCH", title="Alpha", content="one", tags=["tagx", "tagy"]))
    eng.append_episode(_mem_models.MemoryEpisode(episode_id="e2", domain="ARCH", title="Alpha Beta", content="two alpha", tags=["tagz"]))
    t2_a = eng.get_tier2_episodes("ARCH")
    t2_b = eng.get_tier2_episodes("ARCH")
    t3_a = eng.get_tier3_episodes("ARCH")
    hits_adp = eng.recall_hybrid("ARCH", "alpha zebra kappa omega", adaptive=True)
    hits_noadp = eng.recall_hybrid("ARCH", "alpha", adaptive=False)
    hits_cov = eng.recall_hybrid("ARCH", "alpha", adaptive=True)
    eng.close()
    ec_checks = [eng.recall_hybrid("ARCH", "   "), eng.recall_hybrid("ARCH", "?!."), len(t2_a), len(t2_b), len(t3_a), len(hits_adp), len(hits_noadp), len(hits_cov), eng.recall_hybrid("ARCH", "nomatchword"), eng._char_trigram_cosine("", "abc"), eng._char_trigram_cosine("abc", "abc"), 0.0 <= eng._char_trigram_cosine("alpha", "alpine") <= 1.0]
    assert ec_checks == [[], [], 1, 1, 1, 2, 2, 2, [], 0.0, 1.0, True]
    with pytest.raises(ValueError):
        _mem_core.consolidate_similar_episodes(threshold=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        _mem_core.consolidate_similar_episodes(threshold=1.5)


@pytest.mark.integration
def test_c070_mem_engine_core_root_helpers_and_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-070] Copre sync_tier1_capsule, consolidate_similar_episodes, tier3/tier1 eviction in engine_core."""
    monkeypatch.setenv("NK_MODEL_PROFILE", "generation")
    r1 = tmp_path / "r1"
    (r1 / "01_Bug_Diagnostics").mkdir(parents=True)
    assert _mem_core.consolidate_similar_episodes(root=r1)["merged_count"] == 0
    r2 = tmp_path / "r2"
    mem_dir = r2 / "nk_tracking" / "memory_3tier"
    mem_dir.mkdir(parents=True)
    assert _mem_core.consolidate_similar_episodes(root=r2)["merged_count"] == 0
    cap = _mem_core.sync_tier1_capsule(base_dir=mem_dir)
    assert cap["token_cap"] >= 350

    eng = _mem_core.ThreeTierMemoryEngine(base_dir=mem_dir, cache_dir=tmp_path / "sh_c", token_cap=12, profile="generation")
    eng.append_episode(_mem_models.MemoryEpisode(episode_id="ep_a", domain="OPS", title="Same bug fix", content="fix wal lock fast", tags=["wal"]))
    eng.append_episode(_mem_models.MemoryEpisode(episode_id="ep_b", domain="OPS", title="Same bug fix", content="fix wal lock fast!", tags=["lock"], metadata={"source_url": "https://a", "evidence_quote": "q1"}))
    eng.append_episode(_mem_models.MemoryEpisode(episode_id="ep_opp", domain="OPS", title="Same bug fix", content="never fix wal lock avoid"))
    from _internal.memory_3tier_engine import tier1_capsule as t1c
    cap_std = t1c.sync_engine_tier1_capsule_impl(eng, profile="standard")
    t1c.update_shadow_cache_impl(tmp_path / "sh_c", "p1", mem_dir, "OPS", [])
    miss_sc = t1c.read_shadow_cache_impl(tmp_path / "sh_c", "no_p", mem_dir, "OPS")
    cons = eng.consolidate_similar_episodes(domain="OPS", threshold=0.8)
    with pytest.raises(ValueError):
        t1c.consolidate_episodes_impl(eng, domain="OPS", threshold="bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        t1c.consolidate_episodes_impl(eng, domain="OPS", threshold=0.0)
    t1_checks = [eng.get_tier3_episodes("OPS"), cons["merged_count"] >= 1, eng.tier1.get_token_usage("NO_DOMAIN"), eng.tier1.get_context_string("NO_DOMAIN"), cap_std["profile"], miss_sc]
    assert t1_checks == [[], True, 0, "", "standard", None]
    eng.close()


@pytest.mark.integration
def test_c063_transcript_cursor_scan_and_telemetry_v2(tmp_path: Path) -> None:
    """[C-063] Copre _scan_transcript_core, _inspect_transcript_fast, _read_transcript_summary_fast e extract_transcript_telemetry_v2."""
    tp = tmp_path / "tr_resume.jsonl"
    assert _tr_cursor._scan_transcript_core(str(tp))[0] == 0
    tp.write_text("", encoding="utf-8")
    assert _tr_cursor._scan_transcript_core(str(tp))[2] == "{}"
    assert _tr_cursor.extract_transcript_telemetry_v2(tp, fallback_cid="fb-2")["steps"] == 0

    r1 = json.dumps({"source": "USER", "timestamp": 1700000000, "content": "hi", "total_tokens": 120})
    r_cp = json.dumps({"source": "SYSTEM", "type": "COMPACTION", "content": "<CONTEXT_SUMMARY> ok"})
    r2 = json.dumps({"source": "MODEL", "input_tokens": 300, "cache_read_tokens": 50, "content": "step1"})
    tp.write_bytes((r1 + "\n" + r_cp + "\n" + r2).encode("utf-8"))
    res1 = _tr_cursor._scan_transcript_core(str(tp))
    assert res1[0] >= 2
    assert _tr_cursor._scan_transcript_core(str(tp)) == res1
    assert len(_tr_cursor._inspect_transcript_fast(str(tp))) == 4
    assert len(_tr_cursor._read_transcript_summary_fast(str(tp))) == 3

    t1 = _tr_cursor.extract_transcript_telemetry_v2(tp)
    assert (t1["compaction_count"], t1["actual_tokens"], t1["last_user_timestamp"] != "") == (1, 350, True)

    tp.write_bytes((r1 + "\n" + r_cp + "\n" + r2 + "\n" + json.dumps({"source": "MODEL", "input_tokens": 420, "content": "step2"}) + "\n{not_json").encode("utf-8"))
    t2 = _tr_cursor.extract_transcript_telemetry_v2(tp, fallback_cid="fb-1")
    assert (t2["actual_tokens"], t2["steps"] >= 3) == (420, True)

    cp_row = json.dumps({"type": "CHECKPOINT", "source": "SYSTEM", "compacted": True, "total_tokens": 50})
    tp.write_bytes((r1 + "\n" + r2 + "\n" + cp_row + "\n" + r2).encode("utf-8"))
    res2 = _tr_cursor._scan_transcript_core(str(tp))
    assert (res2[0], res2[4] >= 1) == (2, True)


@pytest.mark.integration
def test_c063_session_state_sha_memo_and_baseline_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-063] Copre _compute_workspace_state_sha256 (>=16 file memo), staging sha, _read_fastguard_session_start_ns e resolve_baseline_verification_source."""
    assert len(_sh_state._compute_workspace_state_sha256(tmp_path / "missing_ws")) == 64
    ws = tmp_path / "ws_sha"
    ws.mkdir()
    for i in range(18):
        (ws / f"f{i}.txt").write_text(f"val_{i}", encoding="utf-8")
    h1 = _sh_state._compute_workspace_state_sha256(ws)
    assert h1 == _sh_state._compute_workspace_state_sha256(ws)
    assert len(_sh_state._hash_file_cached(ws / "f0.txt")) == 64

    clean_hash = hashlib.sha256(b"CLEAN_STAGING").hexdigest()
    assert _sh_state._compute_staging_state_sha256(ws) == clean_hash
    (ws / ".staging").mkdir()
    (ws / ".staging" / "m.py").write_text("y = 2\n", encoding="utf-8")
    assert _sh_state._compute_staging_state_sha256(ws) != clean_hash
    assert _sh_state.resolve_baseline_verification_source(ws, "auto")[3] == "FALLBACK_UNVERIFIED"

    fg_dir = ws / "nk_tracking" / "sessions" / "c_fg"
    fg_dir.mkdir(parents=True, exist_ok=True)
    (fg_dir / "fastguard_c_fg.json").write_text('{"session_start_ns": 123456}', encoding="utf-8")
    assert _sh_state._read_fastguard_session_start_ns(ws, "c_fg") == 123456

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
    """[C-070] Copre _run_serialize_mode, --checkpoint-turn, --turn err e --resume-from-anchor in nk_session_handoff.cli."""
    ws = tmp_path / "ws_hcli"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / ".agents").mkdir(parents=True)
    out_d = ws / "out_h"
    assert _handoff_cli.main(["--serialize", "--root", str(ws), "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["lint_result"]["passed"] is True
    assert _handoff_cli.main(["--root", str(ws), "--serialize", "--auto-checkpoint", "--json", "--conversation-id", "cli-s1"]) == 0
    assert "envelope" in json.loads(capsys.readouterr().out)
    assert _handoff_cli.main(["--serialize", "--root", str(ws), "--output-dir", str(out_d), "--persist-brief-id", "IB-20261128-TEST01", "--prompt-text", "Test brief.", "--json"]) == 0
    capsys.readouterr()
    assert (out_d / "session_handoff_latest.json").is_file()
    assert _handoff_cli.main(["--root", str(ws), "--checkpoint-turn", "2", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["turn"] == 2
    assert _handoff_cli.main(["--root", str(ws), "--turn", "bad"]) == 2
    capsys.readouterr()
    assert _handoff_cli.main(["--root", str(ws), "--checkpoint-turn", "2", "--gate-status", "PASS", "--milestone-id", "M2", "--conversation-id", "cli-r1", "--json"]) == 0
    capsys.readouterr()
    assert _handoff_cli.main(["--root", str(ws), "--resume-from-anchor", "--conversation-id", "cli-r1", "--json"]) == 0
    res_r = json.loads(capsys.readouterr().out)
    assert (res_r["turn"], res_r["gate_status"]) == (2, "PASS")


@pytest.mark.integration
def test_c070_handoff_cli_auto_checkpoint_and_active_context(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-070] Copre --auto-checkpoint --dry-run, --serialize PASSIVE_STANDBY, --generate-active-context e scrittura default."""
    ws = tmp_path / "ws_hauto"
    (ws / "nk_tracking").mkdir(parents=True)
    assert _handoff_cli.main(["--root", str(ws), "--serialize", "--dry-run", "--mode", "PASSIVE_STANDBY", "--conversation-id", "cid_ser", "--json"]) == 0
    capsys.readouterr()
    assert _handoff_cli.main(["--root", str(ws), "--auto-checkpoint", "--turn", "2", "--dry-run"]) == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["status"] == "DRY_RUN" and "active_context" in dry_out
    assert _handoff_cli.main(["--root", str(ws), "--generate-active-context", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True
    out_d = ws / "out_def"
    assert _handoff_cli.main(["--root", str(ws), "--output-dir", str(out_d), "--compile-state-handoff"]) == 0
    assert "Template 12" in capsys.readouterr().out or (out_d / "next_session_prompt.md").is_file()


@pytest.mark.integration
def test_c068_qbm_benchmark_runner_inprocess_measure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-068] Copre _load_deleted_rel, _format_qbm_live_result, measure_live_pytest_metrics e _strip_mirror_staging_for_prod."""
    ws = tmp_path / "ws_qbm_m"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / ".staging" / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text('{"deleted_files": ["scripts/del.py"]}', encoding="utf-8")

    deleted = _qbm_bench._load_deleted_rel(ws / ".staging" / ".deleted_files.json")
    assert "scripts/del.py" in deleted and _qbm_bench._load_deleted_rel(ws / "no.json") == set()
    fmt = _qbm_bench._format_qbm_live_result({"passed": 5, "xfailed": 1, "deselected": 2}, {"true_branch_coverage_pct": 85.0}, 1.2, 0, 11, 0)
    assert (fmt["tests_xfailed"], fmt["tests_deselected"], fmt["skills_audited"]) == (1, 2, 11)

    class _FakeRun:
        DEVNULL = -1

        @staticmethod
        def run(*_a: Any, **_kw: Any) -> Any:
            return type("P", (), {"returncode": 0, "stdout": "4 passed in 0.12s", "stderr": ""})()

    monkeypatch.setattr(_qbm_bench, "is_temp_workspace", lambda _p: True)
    monkeypatch.setattr(_qbm_bench, "subprocess", _FakeRun)
    monkeypatch.setattr(_qbm_mod, "subprocess", _FakeRun)
    res = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=False, include_staging=False)
    assert (res["unit_tests_passed"], res["failed_tests"], res["pass_rate_pct"]) == (4, 0, 100.0)
    mir = tmp_path / "mir"
    (mir / ".staging" / "x").mkdir(parents=True)
    _qbm_bench._strip_mirror_staging_for_prod(mir)
    assert (mir / ".staging" / ".gitkeep").is_file()

    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "stg.py").write_text("Y = 2\n", encoding="utf-8")
    cov_f = tmp_path / "cov_fallback.json"
    cov_f.write_text(json.dumps({"totals": {"num_statements": 10, "covered_lines": 8, "num_branches": 4, "covered_branches": 3}}), encoding="utf-8")
    cov_bad = tmp_path / "cov_bad.json"
    cov_bad.write_text("{corrupt", encoding="utf-8")
    cov_tot = _qbm_bench._extract_coverage_totals(cov_f)
    ov_tests = _qbm_bench._collect_overlay_tests(ws, {"tests/test_a.py"}, stg_dir=ws / ".staging")
    ov_scripts = _qbm_bench._collect_overlay_py_scripts(ws, ws / ".staging", {"scripts/del.py"})
    assert [cov_tot["statement_coverage_pct"], cov_tot["true_branch_coverage_pct"], _qbm_bench._extract_coverage_totals(cov_bad)] == [80.0, 75.0, {}]
    assert "scripts/stg.py" in ov_scripts
    assert "test_a.py" in ov_tests


@pytest.mark.integration
def test_c069_qbm_constants_oracle_lock_coherence(tmp_path: Path) -> None:
    """[C-069] Copre tutti i rami (require_lock False/True, valido e fail-closed) di _verify_oracle_lock_coherence."""
    ws = tmp_path / "ws_lock"
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("# A\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    bl = ws / "nk_tracking" / "quality_baseline.json"
    bl.write_text("{}", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl), require_lock=False) == []
    assert "mancante" in _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["message"]

    lk = ws / "nk_tracking" / "oracle_lock.json"
    lk.write_text("[]", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "INVALID_ROOT"
    lk.write_text("{}", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "EMPTY"

    tf = ws / "tests" / "test_x.py"
    tf.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    sha_ok = hashlib.sha256(b"def test_x():\n    assert True\n").hexdigest()
    comb_ok = hashlib.sha256(json.dumps({"test_x.py": sha_ok}, sort_keys=True).encode()).hexdigest()
    lk.write_text(json.dumps({"target": str(ws / "tests"), "files": {"test_x.py": sha_ok}, "combined_sha256": comb_ok}), encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl), require_lock=True) == []

    lk.write_text(json.dumps({"target": str(ws / "tests"), "files": {"test_x.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    assert "Mismatch SHA-256" in _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["message"]
    lk.write_text(json.dumps({"target": str(ws / "tests"), "files": {"test_x.py": sha_ok}, "combined_sha256": "0" * 64}), encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["message"].startswith("Mismatch combined")
    lk.write_text("{bad", encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bl))[0]["current_value"].startswith("ERROR:")


@pytest.mark.integration
def test_g6_sqlite_store_corrupt_cold_and_tier2_bak_recovery(tmp_path: Path) -> None:
    """Copre recupero gzip corrotto, FTS5 search hit, fast-skip SQLite e fallback .bak_1/.bak_2."""
    assert _sqlite_store.read_cold_archive_impl(tmp_path / "missing.gz") == []
    ep1 = _mem_mod.MemoryEpisode(episode_id="c1", domain="OPS", title="Cold Lock", content="WAL recovery data", tags=["wal"])
    cold_gz = tmp_path / "archive.cold.jsonl.gz"
    cold_gz.write_bytes(gzip.compress((ep1.model_dump_json() + "\n").encode("utf-8")) + b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff\xab")
    recovered = _sqlite_store.read_cold_archive_impl(cold_gz)
    assert [e.episode_id for e in recovered] == ["c1"]

    eng = _mem_mod.ThreeTierMemoryEngine(base_dir=tmp_path / "m_cold", cache_dir=tmp_path / "c_cold", profile="generation")
    eng._cold_fts_db_path = tmp_path / "cold_skip.db"
    first = _sqlite_store.get_cached_cold_episodes_impl(eng, cold_gz)
    second = _sqlite_store.get_cached_cold_episodes_impl(eng, cold_gz)
    fts_hits = _sqlite_store.search_cold_fts5_impl(eng, cold_gz, "WAL recovery")
    eng._cold_fts_db_path = tmp_path / "cold_skip_2.db"
    rebound = _sqlite_store.get_cached_cold_episodes_impl(eng, cold_gz)
    no_cold = _sqlite_store.get_cached_cold_episodes_impl(eng, tmp_path / "missing_cold.gz")
    eng.close()
    eng._cold_conn_ref = None
    ephem = _sqlite_store.get_cached_cold_episodes_impl(eng, cold_gz)
    sq_checks = [len(first), len(second), len(fts_hits), len(rebound), no_cold, len(ephem), _sqlite_store.search_cold_fts5_impl(eng, cold_gz, "   "), _sqlite_store.search_cold_fts5_impl(eng, cold_gz, "?!.")]
    assert sq_checks == [1, 1, 1, 1, [], 1, [], []]

    _sqlite_store.archive_to_tier3_impl(tmp_path / "m_cold", "01_Bug_Diagnostics", [])
    _sqlite_store.archive_to_tier3_impl(tmp_path / "m_cold", "01_Bug_Diagnostics", [ep1])
    assert (tmp_path / "m_cold" / "01_Bug_Diagnostics" / "archive.cold.jsonl.gz").is_file()

    t2_file = tmp_path / "nk_tracking" / "episodes.jsonl"
    t2_file.parent.mkdir(parents=True)
    t2_file.write_text("{broken\n", encoding="utf-8")
    t2_file.with_name("episodes.jsonl.bak_1").write_text(ep1.model_dump_json() + "\n", encoding="utf-8")
    assert [e.episode_id for e in _sqlite_store.load_tier2_raw_impl(t2_file)] == ["c1"]


@pytest.mark.integration
def test_g6_int_transcript_cursor_resume_compaction_and_eviction(tmp_path: Path) -> None:
    """[C-063] Copre transcript_cursor resume incrementale con pending_part, compaction in coda, cache hit/invalidation e eviction."""
    from _internal.nk_session_handoff import constants as sh_c

    tp = tmp_path / "cur_resume.jsonl"
    r1 = json.dumps({"source": "USER", "timestamp": 1700000000, "content": "init " + ("x" * 520)})
    r2 = json.dumps({"source": "MODEL", "input_tokens": 200, "content": "ok"})
    tp.write_bytes((r1 + "\n" + r2 + "\n").encode("utf-8"))
    res1 = _tr_cursor._scan_transcript_core(str(tp))
    assert _tr_cursor._scan_transcript_core(str(tp)) == res1

    pending_cp = json.dumps({"source": "SYSTEM", "type": "COMPACTION", "content": "<CONTEXT_SUMMARY> reset", "input_tokens": 50})
    r_usr2 = json.dumps({"source": "USER", "timestamp": 1700000099, "content": "next"})
    r_m2 = json.dumps({"source": "MODEL", "input_tokens": 310, "content": "step2"})
    tp.write_bytes(tp.read_bytes() + (r_usr2 + "\n\n" + pending_cp + "\n" + r_m2 + "\n" + pending_cp).encode("utf-8"))
    res2 = _tr_cursor._scan_transcript_core(str(tp))
    assert [res2[0], res2[3], res2[4]] == [1, 50, 2]

    res_all = _tr_cursor._scan_transcript_core(str(tp), count_all_compactions=True)
    assert res_all[4] == 2
    tp.write_bytes((json.dumps({"source": "USER", "content": "rewritten"}) + "\n").encode("utf-8"))
    assert _tr_cursor._scan_transcript_core(str(tp))[0] == 1
    with sh_c._CURSOR_LOCK:
        sh_c._TRANSCRIPT_CURSOR_CACHE.update(dict.fromkeys((f"dummy_{i}" for i in range(34)), {"file_size": 1}))
    assert _tr_cursor.extract_transcript_telemetry_v2(tmp_path / "missing.jsonl")["steps"] == 0


@pytest.mark.integration
def test_g6_int_mem_models_facades_backup_and_k32(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-061] Copre memory_3tier_engine.models: _ensure_win32_2pc_loaded, _get_kernel32 posix/nt, rotate_circular_backups depth=3."""
    monkeypatch.setattr(_mem_models, "_Win32NamedMutex", _mem_models._UNSET)
    monkeypatch.setattr(_mem_models, "_win32_2pc_atomic_replace", _mem_models._UNSET)
    _mem_models._ensure_win32_2pc_loaded()
    assert _mem_models._acquire_memory_file_mutex(tmp_path / "mx.txt") is not None

    monkeypatch.setattr(_mem_models, "_kernel32", _mem_models._UNSET)
    _mem_models._sync_facade_attr("_kernel32", _mem_models._UNSET)
    monkeypatch.setattr(_mem_models.os, "name", "posix")
    assert _mem_models._get_kernel32() is None
    monkeypatch.setattr(_mem_models, "_kernel32", _mem_models._UNSET)
    _mem_models._sync_facade_attr("_kernel32", _mem_models._UNSET)
    monkeypatch.setattr(_mem_models.os, "name", "nt")
    assert _mem_models._get_kernel32() is not None

    target, bdir = tmp_path / "data.jsonl", tmp_path / "bkp3"
    _mem_models.rotate_circular_backups(tmp_path / "no_src.jsonl", depth=3, backup_dir=bdir)
    for idx in range(3):
        target.write_text(f"v{idx}", encoding="utf-8")
        _mem_models.rotate_circular_backups(target, depth=3, backup_dir=bdir)
    _mem_models.rotate_circular_backups(target, depth=0, backup_dir=bdir)
    with pytest.raises(ValueError):
        _mem_models.resolve_domain("NO_SUCH_DOM")


@pytest.mark.integration
def test_g6_int_sh_cli_main_all_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-063] [C-070] Copre nk_session_handoff.cli main() su tutte le modalita CLI."""
    ws = tmp_path / "ws_cli"
    proj = tmp_path / "proj_cli"
    for r in (ws, proj):
        (r / "nk_tracking").mkdir(parents=True)
        (r / "scripts").mkdir(parents=True)
        (r / ".agents").mkdir(parents=True)
    assert _handoff_cli.get_repo_batch_mutex_name(ws).startswith("Global\\")

    with pytest.raises(ValueError, match="compreso tra 1 e 5"):
        _handoff_cli.main(["--root", str(ws), "--project-root", str(proj), "--checkpoint-turn", "0", "--dry-run"])

    rc_cp = _handoff_cli.main(["--root", str(ws), "--project-root", str(proj), "--checkpoint-turn", "2", "--resume-from-anchor", "--conversation-id", "c_cl1"])
    out_cp = json.loads(capsys.readouterr().out)
    assert rc_cp == 0
    assert out_cp["turn"] == 2

    rc_ac = _handoff_cli.main(["--root", str(ws), "--generate-active-context", "--conversation-id", "c_cl1", "--json"])
    assert rc_ac == 0
    assert json.loads(capsys.readouterr().out)["status"] == "GENERATED"

    rc_ser = _handoff_cli.main(["--root", str(ws), "--serialize", "--mode", "PASSIVE_STANDBY", "--conversation-id", "c_cl1", "--json"])
    assert rc_ser == 0
    assert "envelope" in json.loads(capsys.readouterr().out)

    monkeypatch.setattr(_handoff_cli, "lint_prompt_text", lambda *_a, **_k: ({"passed": False, "violations_count": 1}, 1))
    rc_lf = _handoff_cli.main(["--root", str(ws), "--auto-checkpoint", "--conversation-id", "c_cl2"])
    assert [rc_lf, json.loads(capsys.readouterr().out)["status"]] == [1, "LINT_FAILED"]

    monkeypatch.setattr(_handoff_cli, "_check_git_dirty_fast", lambda *_a, **_k: (True, "s.patch"))
    out_d = ws / "out_t11"
    rc_t11 = _handoff_cli.main(["--root", str(ws), "--output-dir", str(out_d), "--compile-template-11", "--git-stash"])
    assert rc_t11 == 0
    assert "nk_session_bootstrap.py" in capsys.readouterr().out


@pytest.mark.integration
def test_g6_int_sh_constants_tv03_anchor_and_retention(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-063] Copre nk_session_handoff constants e anchor_store (rotation, resume drift, prune)."""
    from _internal.nk_session_handoff import anchor_store as sh_a, constants as sh_c

    assert (sh_c.resolve_session_tracking_dir(tmp_path, None), sh_c.resolve_session_tracking_dir(tmp_path, "bad/id")) == (None, None)
    anc = tmp_path / "anc.jsonl"
    anc.write_text("\n".join(f'{{"i": {i}}}' for i in range(15)) + "\n", encoding="utf-8")
    lines = list(sh_c._iter_anchor_lines_reversed(anc, chunk_bytes=20))
    assert len(lines) == 15 and json.loads(lines[0])["i"] == 14

    bad_sub = tmp_path / "sub_txt.jsonl"
    bad_sub.write_text("<SYSTEM_MESSAGE> sender=parent\n", encoding="utf-8")
    assert sh_c._is_subagent_transcript_tv03(str(tmp_path / "none.jsonl")) is False
    assert sh_c._is_subagent_transcript_tv03(str(bad_sub)) is True

    brain = tmp_path / ".gemini" / "antigravity" / "brain"
    (brain / "c_sub" / ".system_generated" / "logs").mkdir(parents=True)
    sub_f = brain / "c_sub" / ".system_generated" / "logs" / "transcript.jsonl"
    sub_f.write_text('{"content": "<subagent_reminder>"}\n', encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert Path(sh_c._discover_default_transcript()) == sub_f

    monkeypatch.setattr(sh_c.shutil, "which", lambda _n: None)
    assert isinstance(sh_c._resolve_git_executable(), str)

    ws_a = tmp_path / "ws_anc"
    sh_a.record_fsm_checkpoint(2, "M-OK", root=ws_a, state_sha256_override="sha1", conversation_id="c_keep")
    res_ok = sh_a.resume_from_anchor(root=ws_a, state_sha256_override="sha1", conversation_id="c_keep")
    res_dr = sh_a.resume_from_anchor(root=ws_a, state_sha256_override="sha2", conversation_id="c_keep")
    assert (res_ok["status"], res_dr["status"]) == ("RESUMED", "DRIFT_DETECTED")
    sess_root = ws_a / "nk_tracking" / "sessions"
    for i in range(12):
        d = sess_root / f"old_{i}"
        d.mkdir(parents=True, exist_ok=True)
    sh_a.prune_session_tracking_dirs(ws_a, max_sessions=5)
    assert len(list(sess_root.iterdir())) <= 5


@pytest.mark.integration
def test_g6_int_ecosystem_scanner_roots_and_diffs(tmp_path: Path) -> None:
    """[C-063] Copre ecosystem_scanner: resolve_hub_and_project_roots, ignored_non_nk, session_start_ns e build_staging_diffs_for_continuation."""
    from _internal.nk_session_handoff import ecosystem_scanner as eco

    parent_ws = tmp_path / "ws_eco"
    hub = parent_ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    loc_app = parent_ws / "NK Proget" / "Locale" / "LocApp"
    (loc_app / "scripts").mkdir(parents=True)
    ext_app = parent_ws / "NK_External_Projects" / "ExtApp"
    (ext_app / "scripts").mkdir(parents=True)
    (parent_ws / "NK_External_Projects" / "NonNK").mkdir(parents=True)

    assert eco.resolve_hub_and_project_roots(parent_ws) == (hub.resolve(), hub.resolve())
    assert eco.resolve_hub_and_project_roots(ext_app) == (hub.resolve(), ext_app.resolve())
    assert eco.resolve_hub_and_project_roots(loc_app)[1] == loc_app.resolve()
    repos, ignored = eco.discover_ecosystem_repos_detailed(hub, hub, ecosystem_scan=True)
    assert "NonNK" in ignored and len(repos) >= 3

    tr = tmp_path / "tr_start.jsonl"
    tr.write_text(json.dumps({"timestamp_ns": 987654321}) + "\n", encoding="utf-8")
    assert eco.resolve_session_start_ns(hub, "c_missing", tr) == 987654321_000_000_000

    (hub / ".staging" / "scripts").mkdir(parents=True)
    (hub / ".staging" / "scripts" / "new.py").write_text("TOKEN='sk-1234567890abcdef1234567890'\n", encoding="utf-8")
    snaps = [{"repo_id": "NK_Hub", "repo_root": str(hub), "staging_entries": [
        {"rel_path": ".staging/scripts/new.py", "sha256": "a" * 64, "ownership": "OWN_SESSION"},
        {"rel_path": ".staging/scripts/ext.py", "sha256": "b" * 64, "ownership": "EXTERNAL_CONCURRENT"},
    ]}]
    diffs, _ = eco.build_staging_diffs_for_continuation(snaps)
    assert (diffs[0]["action_policy"], diffs[1]["action_policy"]) == ("INCLUDE_FOR_CONTINUATION", "DO_NOT_TOUCH_OR_PROMOTE")


@pytest.mark.integration
def test_g6_int_session_state_sha_git_and_baseline_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-063] Copre session_state: disk_memo hit, _atomic_commit_bytes locked, _check_git_dirty_fast stash e diag baseline."""
    ws = tmp_path / "ws_ss"
    (ws / ".git").mkdir(parents=True)
    for i in range(17):
        f = ws / f"m_{i}.py"
        f.write_text(f"V={i}\n", encoding="utf-8")
    h1 = _sh_state._compute_workspace_state_sha256(ws)
    _sh_state._FILE_HASH_MEMO.clear()
    assert _sh_state._compute_workspace_state_sha256(ws) == h1

    out_b = ws / "nk_tracking" / "locked.json"
    _sh_state._atomic_commit_bytes(ws, out_b, b'{"x": 1}', already_locked=True)
    assert json.loads(out_b.read_text(encoding="utf-8"))["x"] == 1

    stash_dir = tmp_path / "stash_out"
    monkeypatch.setattr(_sh_state.subprocess, "check_output", lambda *_a, **_k: " M x.py\n")
    monkeypatch.setattr(_sh_state.subprocess, "call", lambda *_a, **_k: 0)
    dirty, patch_p = _sh_state._check_git_dirty_fast(ws, "git", stash_output_dir=str(stash_dir))
    assert dirty is True and patch_p is not None and Path(patch_p).is_file()

    (ws / ".staging" / "nk_tracking").mkdir(parents=True)
    (ws / ".staging" / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"tests_total": 33, "pass_rate_pct": 100.0}), encoding="utf-8")
    from _internal.nk_session_handoff import handoff_engine as he
    ho_lat = ws / "nk_tracking" / "handoff" / "session_handoff_latest.json"
    ho_lat.parent.mkdir(parents=True, exist_ok=True)
    ho_lat.write_text("{bad", encoding="utf-8")
    lat_bad = he._load_latest_handoff_json(ws)
    ho_lat.write_text("[1]", encoding="utf-8")
    lat_lst = he._load_latest_handoff_json(ws)
    (ws / "nk_tracking" / "anchor").mkdir(parents=True, exist_ok=True)
    (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-P0", "timestamp": 0}) + "\n", encoding="utf-8")
    ms_p0 = he._resolve_milestone_from_promo_or_pn(ws, {"patch_notes_head": {}}, {"milestone": "M-NEW", "timestamp": 10})
    ms_pn = he._resolve_milestone_from_promo_or_pn(tmp_path / "no_ms", {"patch_notes_head": {"first_section_title": "[V9.9] Title"}}, {"milestone": "M-PN", "timestamp": 2_000_000_000})
    ms_def = he._resolve_milestone_from_promo_or_pn(tmp_path / "no_ms", {"patch_notes_head": {}}, {})
    p_old = he._prefer_newer_promo(ws, "M-CUR", 9_999_999_999_000_000_000)
    _, _, _, _, _, f_chk = he._build_handoff_payload_and_manifest(ws, ws, "c1", "PASSIVE_STANDBY", "TURN_1", "M1", [{"repo_id": "R1", "concurrent_writer_detected": True, "anchor_tail_warning": True}], [], "IB-1", ["R1"], [])
    he_checks = [_sh_state.resolve_baseline_verification_source(ws, "c_none")[3], lat_bad, lat_lst, ms_p0, ms_pn, bool(ms_def), p_old, f_chk]
    assert he_checks == ["DISK_BASELINE_UNVERIFIED_IN_SESSION", {}, {}, "M-NEW", "M-PN", True, "M-CUR", ["CONCURRENT_WRITER:R1", "ANCHOR_WARNING:R1"]]


@pytest.mark.integration
def test_g6_int_tt_oracle_lock_grounding_and_conflict(tmp_path: Path) -> None:
    """[C-065] [C-069] Copre oracle_and_grounding: _hash_target_files, handle_oracle_lock, handle_report_conflict e verify_report_grounding."""
    from _internal.nk_transcript_tools import oracle_and_grounding as og

    ws = tmp_path / "og_ws"
    for d in (ws / "tests", ws / "scripts", ws / "nk_tracking" / "benchmark_suite", ws / ".agents", ws / "nk_genome" / "shards"):
        d.mkdir(parents=True)
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    (ws / "scripts" / "real_mod.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "nk_tracking" / "benchmark_suite" / "b.json").write_text("{}", encoding="utf-8")
    (ws / "nk_genome" / "plan.md").write_text("# Plan\n", encoding="utf-8")
    (ws / "nk_genome" / "modules").mkdir(parents=True)
    (ws / "nk_genome" / "modules" / "m1.md").write_text("# M1\n", encoding="utf-8")
    (ws / "nk_genome" / "other").mkdir()
    (ws / "nk_genome" / "other" / "skip.md").write_text("# Skip\n", encoding="utf-8")
    (ws / "tests" / "junk.tmp").write_text("x", encoding="utf-8")
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# PN\n", encoding="utf-8")

    hmap = og._hash_target_files(ws / "tests")
    hmap_checks = ["../scripts/real_mod.py" in hmap, "../nk_genome/modules/m1.md" in hmap, "../nk_genome/PATCH_NOTES.md" not in hmap, "junk.tmp" not in hmap]
    assert hmap_checks == [True, True, True, True]
    assert "real_mod.py" in og._hash_target_files(ws / "scripts" / "real_mod.py")

    lk = ws / "nk_tracking" / "oracle_lock.json"
    res_c, rc_c = og.handle_oracle_lock("create", ws / "tests", lk)
    res_v, rc_v = og.handle_oracle_lock("verify", ws / "tests", lk)
    res_e, rc_e = og.handle_oracle_lock("create", tmp_path / "empty_dir", lk)
    lk_checks = [rc_c, res_c["passed"], rc_v, res_v["passed"], rc_e]
    assert lk_checks == [0, True, 0, True, 1]

    cf_res, cf_rc = og.handle_report_conflict(root=ws, test_a="t1", test_b="t2", reason="conflict", lane_id="L1")
    cf_out, _ = og.handle_report_conflict(output=tmp_path / "custom_cf.json", test_a="a", test_b="b")
    cf_checks = [cf_rc, cf_res["lane_id"], Path(cf_res["report_path"]).is_file(), Path(cf_out["report_path"]).is_file()]
    assert cf_checks == [0, "l1", True, True]

    rep_ok = ws / "rep.md"
    rep_ok.write_text("python scripts/phantom_a.py\n| `phantom_script.py` |\n`phantom_script.py` (rimosso).\n", encoding="utf-8")
    mf = ws / "nk_genome" / "nk_registry_manifest.json"
    mf.write_text("{corrupt_manifest", encoding="utf-8")
    assert og.verify_report_grounding(tmp_path / "miss_rep.md")["status"] == "MISSING_REPORT"
    assert og.verify_report_grounding(rep_ok, manifest_path=mf)["passed"] is False

    from _internal.nk_compliance_checker import holdout_turn_detector as htd
    segs = htd._split_shell_segments(r'echo "a\"b"; cat x && ls || true')
    cnts = {"holdout_read_calls": 0, "test_edit_calls": 0, "same_turn_test_edits": 0, "holdout_or_same_turn_test_anomalies": 0}
    htd.update_holdout_and_test_turn_counters(cnts, [
        {"name": "edit_file", "arguments": {"Path": "tests/test_a.py"}},
        {"name": "run_command", "arguments": {"CommandLine": "Set-Content scripts/b.py x"}},
        {"name": "run_command", "arguments": {"CommandLine": "Select-String -Path nk_holdout/x.py foo"}},
    ])
    htd_checks = [
        len(segs),
        htd._is_pure_authorized_script_seg("& python -u scripts/platform_runner.py", ("platform_runner",)),
        htd._is_pure_authorized_script_seg("python scripts/platform_runner.py `x", ("platform_runner",)),
        htd.is_holdout_read_call("run_command", {"CommandLine": "Select-String -Pattern oracle_holdout -Path scripts/a.py"}),
        htd.is_holdout_read_call("run_command", {"CommandLine": "Select-String oracle_holdout"}),
        htd.is_holdout_read_call("run_command", {"CommandLine": "python scripts/platform_runner.py oracle_holdout"}),
        htd.is_test_edit_call("run_command", {"CommandLine": "python scripts/win32_2pc_engine.py"}),
        htd.is_test_edit_call("run_command", {"CommandLine": "Set-Content tests/test_a.py x"}),
        htd._is_shell_nontest_write({"CommandLine": "python scripts/ast_guard_validator.py"}),
        cnts["same_turn_test_edits"],
        cnts["holdout_or_same_turn_test_anomalies"],
    ]
    assert htd_checks == [4, True, False, False, True, False, False, True, False, 1, 1]


@pytest.mark.integration
def test_g6_int_tt_locate_helper_hydration_and_events(tmp_path: Path) -> None:
    """[C-065] Copre locate_helper: discover_active_main_transcript (>25 dirs / max_age), load_transcript_records step_index e parse_transcript_events."""
    from _internal.nk_transcript_tools import locate_helper as lh

    assert lh.discover_active_main_transcript(brain_dir=tmp_path / "missing_brain") is None
    brain = tmp_path / "brain_26"
    for i in range(26):
        (brain / f"c_{i}" / ".system_generated" / "logs").mkdir(parents=True)
    tr_ok = brain / "c_0" / ".system_generated" / "logs" / "transcript.jsonl"
    tr_ok.write_text(json.dumps({"source": "USER", "content": "hi"}) + "\n", encoding="utf-8")
    assert lh.discover_active_main_transcript(brain_dir=brain, max_age_seconds=60.0) == tr_ok.resolve()

    tr_m = brain / "c_1" / ".system_generated" / "logs" / "transcript.jsonl"
    tr_m.write_text(
        json.dumps({"source": "USER", "step_index": 1, "content": "q"}) + "\n\n{bad_json\n"
        + json.dumps({"source": "MODEL", "step_index": 9, "truncated_fields": ["content"], "content": "x", "tool_calls": [{"id": "t1", "name": "read_file", "arguments": {"Path": "a.py"}}]}) + "\n"
        + json.dumps({"source": "TOOL", "call_id": "t1", "output": "done"}) + "\n",
        encoding="utf-8",
    )
    (brain / "c_1" / ".system_generated" / "logs" / "transcript_full.jsonl").write_text(
        json.dumps({"source": "MODEL", "step_index": 9, "content": "full_step_9", "tool_calls": [{"id": "t1", "name": "read_file", "arguments": {"Path": "a.py"}}]}) + "\n", encoding="utf-8"
    )
    recs = lh.load_transcript_records(tr_m, only_after_last_turn=True, hydrate_truncated=True)
    recs_all = lh.load_transcript_records(tr_m, only_after_last_turn=False, hydrate_truncated=False)
    evs = lh.parse_transcript_events(tr_m)
    cnt_miss = lh.count_transcript_steps(tmp_path / "missing_tr.jsonl")
    cnt_real = lh.count_transcript_steps(tr_m)
    assert [recs[0]["content"], len(recs_all) >= 3, evs[-1]["corr_tool"], cnt_miss, cnt_real[0]] == ["full_step_9", True, "read_file", (0, 0, 0), 3]
    assert lh.load_transcript_records(tmp_path / "missing_tr.jsonl") == []
    assert [lh.locate_transcript()[1], lh.locate_transcript(transcript_arg=str(tr_ok))[1]] == [2, 0]


@pytest.mark.integration
def test_g6_int_tt_cli_all_subcommands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-065] [C-069] Copre nk_transcript_tools.cli main() su tutti i subcomandi e rami FAIL/PASS."""
    from _internal.nk_transcript_tools import cli as tt_cli

    ws = tmp_path / "tt_cli_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    h_py = ws / "nk_tracking" / "oracle_holdout" / "h.py"
    h_py.write_text("assert 1\n", encoding="utf-8")
    tr = tmp_path / "tr_cli.jsonl"
    tr.write_text(json.dumps({"source": "USER", "content": "ok"}) + "\n", encoding="utf-8")
    tr_bad = tmp_path / "tr_bad.jsonl"
    tr_bad.write_text(json.dumps({"source": "MODEL", "tool_calls": [{"name": "write_file", "arguments": {"Path": "NK_Hub/scripts/prod.py"}}]}) + "\n", encoding="utf-8")
    tr_ev = tmp_path / "tr_ev.jsonl"
    tr_ev.write_text(json.dumps({"source": "MODEL", "content": "exit_code: 0 5 passed in 0.1s", "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "python -B ok.py"}}]}) + "\n", encoding="utf-8")
    rep = tmp_path / "rep_cli.md"
    rep.write_text("# Report\n", encoding="utf-8")
    mf = tmp_path / "mf_cli.json"
    mf.write_text(json.dumps({"scripts_index": {"ok.py": {}}}), encoding="utf-8")
    brain_cli = tmp_path / "brain_cli"
    (brain_cli / "cid_ok" / ".system_generated" / "logs").mkdir(parents=True)
    (brain_cli / "cid_ok" / ".system_generated" / "logs" / "transcript.jsonl").write_text(tr_ev.read_text(encoding="utf-8"), encoding="utf-8")

    cmds = (
        (["locate", "--transcript", str(tr)], 0),
        (["compliance", "--transcript", str(tr)], 0),
        (["compliance", "--transcript", str(tr_bad)], 1),
        (["compliance", "--conversation-id", "cid_ok", "--brain-dir", str(brain_cli)], 0),
        (["compliance", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path)], 2),
        (["evidence", "--transcript", str(tr_ev)], 0),
        (["evidence", "--conversation-id", "cid_ok", "--brain-dir", str(brain_cli)], 0),
        (["evidence", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path), "--message", "exit_code: 0"], 0),
        (["evidence", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path)], 2),
        (["oracle-lock", "freeze", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"], 0),
        (["oracle-lock", "verify", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"], 0),
        (["report-conflict", "--root", str(ws), "--lane-id", "L1", "--test-a", "a", "--test-b", "b"], 0),
        (["lint-ears", "--text", "WHEN x THEN system SHALL y"], 0),
        (["lint-ears", "--file", str(rep)], 0),
        (["verify-grounding", "--report", str(rep), "--manifest", str(mf)], 0),
        (["lint-ste100", "--text", "Questa frase contiene molte parole aggiuntive per superare il limite massimo consentito di venti parole nello standard tecnico senza alcuna eccezione possibile.", "--strict"], 1),
        (["lint-ste100", "--file", str(rep)], 0),
        (["lint-prompt", "--file", str(rep)], 0),
    )
    for argv, exp_rc in cmds:
        assert tt_cli.main(argv) == exp_rc
        capsys.readouterr()

    h_py.write_text("assert 2\n", encoding="utf-8")
    assert tt_cli.main(["oracle-lock", "verify", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"]) == 1
    capsys.readouterr()


@pytest.mark.integration
def test_g6_int_qbm_constants_oracle_locks_and_floors(tmp_path: Path) -> None:
    """[C-067] [C-069] Copre quality_baseline_manager.constants: _atomic_write_baseline error, extra hub locks e _check_single_oracle_entry edges."""
    with pytest.raises(ValueError):
        _qbm_const._atomic_write_baseline(str(tmp_path / "nan.json"), {"v": float("nan")})

    ws = tmp_path / "qbm_hub"
    for d in (ws / ".agents" / "skills", ws / "nk_genome", ws / "scripts", ws / "tests", ws / "nk_tracking"):
        d.mkdir(parents=True)
    (ws / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
    assert _qbm_const._is_full_hub_for_locks(ws) is True

    bl = ws / "nk_tracking" / "quality_baseline.json"
    bl.write_text("{}", encoding="utf-8")
    (ws / "tests" / "test_1.py").write_text("assert True\n", encoding="utf-8")
    sha1 = hashlib.sha256(b"assert True\n").hexdigest()
    lk = ws / "nk_tracking" / "oracle_lock.json"
    lk.write_text(json.dumps({"target": str(ws / "tests"), "files": {"test_1.py": "bad_hex"}}), encoding="utf-8")
    anoms = _qbm_const._verify_oracle_lock_coherence(str(bl), require_lock=True)
    assert any("non valido" in a["message"] for a in anoms)
    assert any("oracle_lock_holdout.json" in str(a.get("field")) for a in anoms)
    assert _qbm_const._check_single_oracle_entry(ws, ws / "tests", "missing.py", sha1, {}, {}, {}) is not None


@pytest.mark.integration
def test_g6_int_qbm_ratchet_core_cas_eval_and_recal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-066] [C-067] Copre ratchet_core: _evaluate_baseline_compliance, CAS mismatch, update gate fail e recalibrate governance."""
    from _internal.quality_baseline_manager import ratchet_core as _ratchet_core

    gov_auth = importlib.import_module("_internal.win32_2pc_engine.governance_auth")
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    bp.parent.mkdir(parents=True)

    ro_miss = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics())
    assert ro_miss["status"] == "MISSING"
    assert _ratchet_core.check_baseline_compliance(str(bp), {"a": float("nan")})["status"] == "ERROR"

    bp.write_text("{corrupt", encoding="utf-8")
    assert _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics())["status"] == "ERROR"
    assert _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(5))["status"] == "REJECTED"

    bp.write_text(json.dumps({"metrics": ["bad_list"]}), encoding="utf-8")
    assert _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics())["status"] == "ERROR"

    bp.write_text(json.dumps({"unit_tests_passed": 99, "pass_rate_pct": 100.0, "per_grid_counts": {"G1": 1}, "hallucination_rate": 99.0}), encoding="utf-8")
    upd_flat = _ratchet_core.update_baseline_metrics(str(bp), {**_make_qbm_12_metrics(101, 91.0, 91.0, 81.0), "per_grid_counts": {"G1": 1}, "hallucination_rate": 99.0})
    saved_flat = json.loads(bp.read_text(encoding="utf-8"))
    cas_rej = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(102, 92.0, 92.0, 82.0), expected_baseline_sha256="0" * 64)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "hmac.key"))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces.json"))
    gov_auth.ensure_governance_hmac_key()
    rc_checks = [
        upd_flat["status"],
        "per_grid_counts" in saved_flat["metrics"],
        "hallucination_rate" in saved_flat["metrics"],
        cas_rej["status"],
        _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=5)["status"],
        _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=95, allow_ratchet_down=True, governance_token="bad_tok", require_governance_auth=True)["status"],
    ]
    assert rc_checks == ["UPDATED", False, False, "REJECTED", "REJECTED", "REJECTED"]


@pytest.mark.integration
def test_g6_int_qbm_benchmark_runner_parallel_and_single(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-068] Copre benchmark_runner: parallel/single nvme, _strip_mirror_staging_for_prod, skills counter e prod mode."""
    assert _qbm_bench._can_use_qbm_parallel(True, 4, _qbm_bench.subprocess) is True
    assert _qbm_bench._can_use_qbm_parallel(False, 4, _qbm_bench.subprocess) is False
    assert _qbm_bench._resolve_qbm_ws_and_stg(None, None, None, False)[0].is_dir()

    mir = tmp_path / "mir"
    (mir / ".staging" / "x").mkdir(parents=True)
    _qbm_bench._strip_mirror_staging_for_prod(None)
    _qbm_bench._strip_mirror_staging_for_prod(mir)
    assert (mir / ".staging" / ".gitkeep").is_file()
    assert _qbm_bench._invoke_skills_counter(tmp_path, set(), None, False) == 0

    monkeypatch.setattr(_qbm_bench, "should_use_parallel_shards", lambda *_a, **_k: [])
    assert _qbm_bench._run_qbm_parallel_nvme(tmp_path, {}, False) is None
    monkeypatch.setattr(_qbm_bench, "should_use_parallel_shards", lambda *_a, **_k: ["tests/test_a.py"])
    monkeypatch.setattr(_qbm_bench, "run_parallel_pytest_shards", lambda **_k: {"log_text": "2 passed in 0.1s", "duration_s": 0.2, "rc": 0})
    par_res = _qbm_bench._run_qbm_parallel_nvme(tmp_path, {}, True)
    assert par_res is not None and par_res[0]["passed"] == 2 and par_res[3] == 0

    fake_sub = type("S", (), {"DEVNULL": -1, "run": staticmethod(lambda *_a, **_k: type("P", (), {"returncode": 0, "stdout": "3 passed in 0.1s", "stderr": ""})())})
    s_res = _qbm_bench._run_qbm_single_nvme(tmp_path, ["tests"], {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, True, fake_sub)
    assert s_res[0]["passed"] == 3 and s_res[3] == 0

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_one.py").write_text("assert True\n", encoding="utf-8")
    monkeypatch.setattr(_qbm_bench, "is_temp_workspace", lambda _p: False)
    monkeypatch.setattr(_qbm_bench, "mirror_workspace_to_nvme", lambda *_a, **_k: tmp_path / "mir_run" / "ws")
    (tmp_path / "mir_run" / "ws" / ".staging").mkdir(parents=True)
    monkeypatch.setattr(_qbm_bench, "_prepare_qbm_targets", lambda _w, _m, _o, _e, **_k: (tmp_path, ["tests"]))
    monkeypatch.setattr(_qbm_bench, "_facade_attr", lambda n, d: fake_sub if n == "subprocess" else d)
    live_prod = _qbm_bench.measure_live_pytest_metrics(tmp_path, include_staging=False)
    assert live_prod["unit_tests_passed"] == 3


@pytest.mark.integration
def test_g6_int_compliance_eval_and_scan_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-065] Copre nk_compliance_checker cli, rules_evaluator (statuses/DDI/RSI) e transcript_scan."""
    from _internal.nk_compliance_checker import cli as cc_cli, rules_evaluator as cc_eval, transcript_scan as cc_scan

    ws = tmp_path / "cc_ws"
    (ws / "nk_tracking").mkdir(parents=True)
    tr_local = tmp_path / "brain" / "cid_cc" / "transcript.jsonl"
    tr_local.parent.mkdir(parents=True)
    tr_local.write_text('{"source": "USER", "content": "Implementa"}\n', encoding="utf-8")
    (tr_local.parent / "rsi_telemetry.jsonl").write_text('{"session_id": "other", "fitness_q": 10}\n{"session_id": "cid_cc", "fitness_q": 96.0}\n', encoding="utf-8")
    assert cc_eval.lookup_rsi_telemetry_score(ws, tr_local) == (True, 96.0)

    checker = cc_cli.NKComplianceChecker(workspace_root=ws)
    assert checker.audit_transcript(None, conversation_id="")["status"] == "ERROR"
    assert checker.audit_transcript(tmp_path / "no_tr.jsonl")["status"] == "ERROR"
    for st_name in ("UNMEASURED", "WARN", "YELLOW", "RED"):
        fake_cls = type("FS", (), {"__init__": lambda self, **_k: None, "analyze_transcript": lambda self, *_a, **_k: {"status": st_name, "step_count": 5, "estimated_tokens": 1000, "max_consecutive_direct_audit": 15, "swarm_hygiene_violations_count": 1}})
        monkeypatch.setattr(cc_eval, "_resolve_context_sentry_cls", lambda cls=fake_cls: cls)
        res = cc_eval.evaluate_compliance_scores(checker, tr_local, [], {
            "total_steps": 5, "total_tool_calls": 10, "polling_calls": 0, "subagents_invoked": 0, "subagents_polled": 0,
            "write_calls": 2, "code_write_calls": 2, "external_unstage_writes": 0, "error_steps": 1, "win32_2pc_executed": False,
            "holdout_read_calls": 0, "test_edit_calls": 0, "same_turn_test_edits": 0, "holdout_or_same_turn_test_anomalies": 0, "online_write_calls": 0,
            "max_direct_tool_calls_streak": 14, "has_non_exempt_user_turn": True, "meta_prompt_gate_executed": False,
            "ast_guard_executed": False, "healing_loop_executed": False, "bootstrap_executed": False,
            "blind_read_errors": 0, "write_burst_steps": 0, "command_error_steps": 0,
        })
        assert res["status"] == "FAIL" and res["metrics"]["context_sentry_status"] == st_name

    tr_scan = tmp_path / "scan.jsonl"
    tr_scan.write_text(
        json.dumps({"source": "MODEL", "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "python vibe_sprint_router.py --meta-prompt-gate && python ast_guard_validator.py && python auto_heal_pipeline.py"}}], "output": "Command exited with code 0\nCONVERGED_OPTIMAL"}) + "\n"
        + json.dumps({"source": "TOOL", "status": "ERROR", "content": "Command exited with code 1"}) + "\n",
        encoding="utf-8",
    )
    _, metrics = cc_scan.scan_transcript_metrics(tr_scan)
    assert (metrics["ast_guard_executed"], metrics["meta_prompt_gate_executed"], metrics["healing_loop_executed"], metrics["saw_converged_optimal"], metrics["command_error_steps"]) == (True, True, True, True, 1)

    monkeypatch.setattr(cc_eval, "_resolve_context_sentry_cls", lambda: cc_eval.NKContextSentry)
    tr_ok_cli = tmp_path / "pass_cli.jsonl"
    tr_ok_cli.write_text('{"source": "USER", "content": "avvia ambiente nk"}\n{"source": "MODEL", "content": "ok"}\n', encoding="utf-8")
    monkeypatch.setenv("NK_CONVERSATION_ID", "")
    rc_err = cc_cli.main(["--json"])
    rc_pass = cc_cli.main(["--transcript", str(tr_ok_cli), "--json"])
    rc_fail_human = cc_cli.main(["--transcript", str(tr_scan), "--min-score", "101"])
    monkeypatch.setattr(cc_scan._tt, "locate_transcript", lambda _ws, cid: ({"transcript_path": str(tr_ok_cli) if cid == "cid_hit" else str(tmp_path / "miss.jsonl")}, 0))
    rc_cid = cc_cli.main(["--conversation-id", "cid_hit", "--json"])
    cid_miss = cc_cli._resolve_transcript_by_cid("cid_miss")
    out_h = capsys.readouterr().out
    cli_c = [rc_err, rc_pass, rc_fail_human, rc_cid, cid_miss, "[NK-COMPLIANCE]" in out_h]
    assert cli_c == [1, 0, 1, 0, None, True]


@pytest.mark.integration
def test_g6_int_context_sentry_transcript_tail_backscan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-064] Copre nk_context_sentry cli, thresholds_proxy lazy attrs e transcript_tail."""
    from _internal.nk_context_sentry import cli as cs_cli, thresholds_proxy as tp, transcript_tail as cs_tail

    sentry = cs_cli.NKContextSentry(workspace_root=tmp_path, profile="standard")
    assert cs_tail.find_last_compaction_offset_impl(tmp_path / "missing.jsonl") == 0
    assert cs_tail.analyze_transcript_impl(sentry, tmp_path / "missing.jsonl")["status"] == "ERROR"

    monkeypatch.setattr(cs_tail, "CONTEXT_BACKSCAN_CHUNK_BYTES", 80)
    tr = tmp_path / "cs_big.jsonl"
    cp_row = json.dumps({"source": "SYSTEM", "content": "<CONTEXT_SUMMARY> compacted"})
    tail_rows = [json.dumps({"source": "MODEL", "content": "step " * 10, "thinking": "t" * 40}) for _ in range(4)]
    tr.write_text(cp_row + "\n" + "\n".join(tail_rows) + "\n", encoding="utf-8")
    assert cs_tail.find_last_compaction_offset_impl(tr) == 0

    pre = [
        {"source": "SYSTEM", "content": "### Blocco 1 init"},
        {"source": "SYSTEM", "content": "[NK-HUB] injected by a hook"},
        {"source": "MODEL", "content": "work", "thinking": "think", "tool_calls": [{"name": "write_file"}] * 4},
        {"source": "TOOL", "status": "ERROR", "content": "FileNotFoundError"},
    ]
    rep = cs_tail.analyze_transcript_impl(sentry, tr, profile="standard", actual_context_tokens=-5, preloaded_records=pre)
    assert rep["step_count"] == 4 and rep["write_burst_steps"] == 1 and rep["swarm_hygiene_violations_count"] == 0
    assert "idle_gap_seconds" in cs_tail.compute_tail_resilience_flags_impl(tr, 100, True)

    monkeypatch.setenv("NK_CONVERSATION_ID", "")
    rc_sa = cs_cli.main(["--verbose"])
    out_sa = capsys.readouterr().out
    rc_red = cs_cli.main(["--transcript", str(tr), "--actual-context-tokens", "999999", "--verbose"])
    capsys.readouterr()
    assert (rc_sa, rc_red, "Max consecutive" in out_sa) == (0, 1, True)
    assert isinstance(tp.get_lazy_threshold_attr("_THRESHOLDS_DATA"), dict)
    assert isinstance(tp.get_lazy_threshold_attr("_GEN_CS"), dict)
    with pytest.raises(AttributeError):
        tp.get_lazy_threshold_attr("_NO_SUCH_THRESH")
