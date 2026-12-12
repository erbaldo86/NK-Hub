# -*- coding: utf-8 -*-
"""
Suite Integration Grid-7 G6 Consolidata (C-061..C-070, C-090, C-091):
QBM Benchmark Runner, Skill Golden Evals, CLI, Transcript Grounding e E2E Cross-Session.
Modulo: tests/test_g6_integration.py.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest
from conftest import WORKSPACE_ROOT, load_nk_script_module
from fakes.sovereign_fakes import (
    FakeQbmRunner,
    FakeSubprocessResult,
    FakeWorkspaceBuilder,
    make_qbm_12_metrics,
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g6]

_tr_mod = load_nk_script_module("nk_transcript_tools")
_qbm_mod = load_nk_script_module("quality_baseline_manager")
_bench_mod = importlib.import_module("_internal.quality_baseline_manager.benchmark_runner")
_qbm_bench = _bench_mod
_qbm_const = importlib.import_module("_internal.quality_baseline_manager")
_qbm_cli = importlib.import_module("_internal.quality_baseline_manager")
_engine_core = importlib.import_module("_internal.memory_3tier_engine.engine_core")
_mem_core = _engine_core
_sqlite_store = importlib.import_module("_internal.memory_3tier_engine.storage_and_capsule")
_search_mod = importlib.import_module("_internal.memory_3tier_engine")
_tier1_mod = importlib.import_module("_internal.memory_3tier_engine.storage_and_capsule")
import _internal.memory_3tier_engine as _mem_models  # noqa: E402
from _internal.memory_3tier_engine import engine_core as _mem_cli  # noqa: E402
_handoff_mod = load_nk_script_module("nk_session_handoff")
_tr_cursor = importlib.import_module("_internal.nk_session_handoff")
from _internal.nk_session_handoff import (  # noqa: E402
    cli as _handoff_cli,
    constants as _sh_const,
    handoff_engine as _sh_engine,
    session_state as _sh_state,
)
from _internal.nk_transcript_tools import (  # noqa: E402
    locate_and_compliance as _tt_locate,
    oracle_and_grounding as _tt_og,
)
import _internal.nk_transcript_tools as _tt_cli  # noqa: E402

_MISSING = object()
_DOM04_SKILL_REFS: Dict[str, str] = {
    "NK-Security-Auditor": "references/mode_sast_audit.md",
    "NK-Oracle-Evaluator": "references/mode_oracle_gate.md",
}


@contextlib.contextmanager
def _attr_ctx(obj: Any, attr: str, val: Any) -> Iterator[None]:
    had = hasattr(obj, attr)
    prev = getattr(obj, attr, _MISSING)
    setattr(obj, attr, val)
    try:
        yield
    finally:
        if had and prev is not _MISSING:
            setattr(obj, attr, prev)
        elif hasattr(obj, attr):
            delattr(obj, attr)


@contextlib.contextmanager
def _env_ctx(**updates: Optional[str]) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in updates}
    try:
        for k, v in updates.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


def _call_exc_name(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
    except BaseException as exc:
        return type(exc).__name__
    return ""


class _FakeSubprocess:
    """Stub pure-stdlib di subprocess basato su FakeSubprocessResult."""

    DEVNULL = -1

    def __init__(self, stdout: str = "4 passed in 0.12s", returncode: int = 0) -> None:
        self._stdout = stdout
        self._returncode = returncode

    def run(self, *_a: Any, **_kw: Any) -> FakeSubprocessResult:
        return FakeSubprocessResult(returncode=self._returncode, stdout=self._stdout)


class _FakeShardSequence:
    """Restituisce prima [] e poi una lista shard pytest deterministica."""

    def __init__(self) -> None:
        self._calls = 0

    def __call__(self, *_a: Any, **_k: Any) -> List[str]:
        self._calls += 1
        return [] if self._calls == 1 else ["tests/test_a.py"]


class _FakeMirrorFn:
    """Stub deterministico di mirror_workspace_to_nvme."""

    def __init__(self, target: Path) -> None:
        self._target = target

    def __call__(self, *_a: Any, **_k: Any) -> Path:
        return self._target


def _fake_parallel_shards_ok(**_k: Any) -> Dict[str, Any]:
    return {"log_text": "2 passed in 0.1s", "duration_s": 0.2, "rc": 0}


def _fake_is_real_ws(_p: Path) -> bool:
    return False


def _fake_lint_fail(*_a: Any, **_k: Any) -> tuple[Dict[str, Any], int]:
    return ({"passed": False, "violations_count": 1}, 1)


def _fake_git_dirty(*_a: Any, **_k: Any) -> tuple[bool, str]:
    return (True, "s.patch")


def _fake_git_check_output(*_a: Any, **_k: Any) -> str:
    return " M x.py\n"


def _fake_git_call(*_a: Any, **_k: Any) -> int:
    return 0


# ---------------------------------------------------------------------------
# Helper dedicati al test lint-exempted test_skill_evals_golden_set_and_contracts
# ---------------------------------------------------------------------------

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
    max_words = int(global_inv.get("max_sentence_words", 32))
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
        ste_res = _tr_mod.verify_ste100_compliance(ref_content, max_sentence_words=32)
        assert ste_res["passed"] is True, f"{skill_name}/{ref_rel}: {ste_res.get('violations')}"


def _collect_qbm_constants_snapshot() -> tuple[Any, ...]:
    return (
        len(_qbm_const.REQUIRED_RATCHET_KEYS),
        _qbm_const.MIN_GOLDEN_TESTS_FLOOR,
        _qbm_const.GRID_GOLDEN_FLOOR,
        _qbm_const.MAX_TESTS_PER_GRID,
        _qbm_const.MAX_P0_TESTS,
        _qbm_const.MAX_TOTAL_TESTS_CEIL,
        _qbm_const.resolve_effective_floors(None, {"grid_mode": True}),
        _qbm_const.resolve_effective_floors(str(WORKSPACE_ROOT / "nk_tracking" / "quality_baseline.json"), {}),
        _qbm_const.resolve_effective_floors(None, {}),
        _qbm_const._is_hex_sha256("a" * 64),
        _qbm_const._is_hex_sha256("invalid"),
    )


def test_skill_evals_golden_set_and_contracts() -> None:
    """C-069: Preserva verifiche Zero-Mock di skill_golden_eval_set.json, shards DOM, JIT refs e QBM constants."""
    eval_cfg = _load_golden_eval_config()
    global_inv = eval_cfg["global_invariants"]
    skill_specs: List[Dict[str, Any]] = list(eval_cfg.get("skills", []))
    assert len(skill_specs) == 6
    names = {s["name"] for s in skill_specs}
    assert "NK-Orchestrator" in names and "NK-Oracle-Evaluator" in names
    for skill_spec in skill_specs:
        _verify_single_skill_contract(skill_spec, global_inv)
    _verify_domain_shards_budget_and_modes()
    _verify_dom04_skills_and_jit_refs(skill_specs)
    assert _collect_qbm_constants_snapshot() == (12, 93, 35, 150, 30, 1050, (93, 85.0, 75.0, False), (35, 55.0, 45.0, True), (93, 85.0, 75.0, False), True, False)


# ---------------------------------------------------------------------------
# Helper 0-assert per i 6 test L2 di integrazione
# ---------------------------------------------------------------------------

def _setup_w4_diet_snapshot() -> Dict[str, Any]:
    eco_audits = importlib.import_module("_internal.rsi_convergence_engine.eco_audits")
    reg_core = importlib.import_module("_internal.nk_session_handoff.registry_core")

    def _load_overlay_json(rel: str) -> Dict[str, Any]:
        stg = WORKSPACE_ROOT / ".staging" / rel
        target = stg if stg.is_file() else WORKSPACE_ROOT / rel
        with target.open(encoding="utf-8") as fh:
            return json.load(fh)

    cards = _load_overlay_json("nk_genome/configs/tensor_rsi/agent_cards.json")
    sat = _load_overlay_json("nk_genome/configs/saturation_thresholds.json")
    md_files = sorted((WORKSPACE_ROOT / ".agents").rglob("*.md"))
    total_bytes = sum(p.stat().st_size for p in md_files)
    always_files = [WORKSPACE_ROOT / ".agents" / "AGENTS.md", *sorted((WORKSPACE_ROOT / ".agents" / "rules").glob("*.md"))]
    always_bytes = sum(p.stat().st_size for p in always_files if p.is_file())
    ste_flags = (
        eco_audits._should_check_ste100(Path("nk_genome/nk_registry_manifest.json"), "", "nk_genome/nk_registry_manifest.json", "code_rsi", True),
        eco_audits._should_check_ste100(Path("PATCH_NOTES.md"), "", "PATCH_NOTES.md", "code_rsi", True),
        eco_audits._should_check_ste100(Path(".agents/AGENTS.md"), "", ".agents/AGENTS.md", "code_rsi", True),
    )
    disp = reg_core.NKRegistryIndexer(workspace_root=WORKSPACE_ROOT).build_intent_dispatch_table()
    agents = {entry["primary_agent"] for entry in disp.values()}
    return {
        "counts": (len(cards["skills"]), len(cards["native_agents"]), sorted(sat["profiles"].keys())),
        "md_diet": (len(md_files), total_bytes <= 18_000, always_bytes <= 4_720),
        "ste_flags": ste_flags,
        "agents": agents,
    }


@pytest.mark.integration
def test_g6_w4_agents_diet_and_ste100_contract() -> None:
    """[C-065][C-069] Verifica contratto Wave 4: 6 skill, 4 sub-agenti, 2 profili, budget .agents/, STE100 e dispatch table."""
    got = _setup_w4_diet_snapshot()
    assert got["counts"] == (6, 4, ["generation", "standard"])
    assert got["md_diet"] == (15, True, True)
    assert got["ste_flags"] == (False, False, True)
    expected_skills = {
        "NK-Orchestrator", "NK-System-Architect", "NK-Python-Async-Builder",
        "NK-Security-Auditor", "NK-Oracle-Evaluator", "NK-Scribe-Memory",
    }
    assert "NK-Ideator" not in got["agents"]
    assert expected_skills.issubset(got["agents"])


def _run_c070_e2e_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "e2e_ws"
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# Notes\n## [5.0.0-GRID7] E2E\n- Cross-session\n", encoding="utf-8")
    mem_dir = ws / "nk_tracking" / "memory_3tier"
    with _engine_core.ThreeTierMemoryEngine(base_dir=mem_dir, sliding_window_max=2, cache_dir=tmp_path / "c1", profile="generation") as eng1:
        eng1.append_episode(_mem_models.MemoryEpisode(episode_id="ep1", domain="DEVX", title="Cold archive retention", content="Archive old decisions safely", tags=["cold"]))
        eng1.append_episode(_mem_models.MemoryEpisode(episode_id="ep2", domain="DEVX", title="Active rule two", content="Keep sliding window lean", tags=["t2"]))
        eng1.append_episode(_mem_models.MemoryEpisode(episode_id="ep3", domain="DEVX", title="Active rule three", content="Verify handoff envelope sha", tags=["ho"]))
        cap1 = eng1.sync_tier1_capsule(profile="generation")
    b_path = ws / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(b_path), make_qbm_12_metrics(98, 91.0, 91.0, 81.0, duration_s=3.5))
    cp = _handoff_mod.record_fsm_checkpoint(turn=4, gate_status="PASS", milestone_id="NK-GEN-5.0.0", root=ws, conversation_id="cid_e2e_70")
    ho = _handoff_mod.serialize_handoff_v2(ws, ws, mode="ACTIVE_CONTINUATION", ecosystem_scan=False, conversation_id="cid_e2e_70", prompt_text="Verify cross-session E2E")
    with _engine_core.ThreeTierMemoryEngine(base_dir=mem_dir, sliding_window_max=2, cache_dir=tmp_path / "c2", profile="generation") as eng2:
        hits = eng2.recall_hybrid("DEVX", "cold archive retention", top_k=2)
        resumed = _handoff_mod.resume_from_anchor(root=ws, conversation_id="cid_e2e_70")
        saved_metrics = {k: v["value"] for k, v in json.loads(b_path.read_text(encoding="utf-8"))["metrics"].items()}
        qbm_chk = _qbm_mod.check_baseline_compliance(str(b_path), saved_metrics)
        s2_tup = (len(eng2.get_tier2_episodes("DEVX")), len(eng2.get_tier3_episodes("DEVX")), any(e.episode_id == "ep1" for e, _ in hits))

    base_j, cap_out, base_t = tmp_path / "mem_cli_j", tmp_path / "cap.json", tmp_path / "mem_cli_txt"
    json_res: List[Tuple[int, bool]] = []
    for argv, key, expected in (
        (["--base-dir", str(base_j), "--append", "--domain", "ARCH", "--title", "Pattern A", "--content", "alpha beta gamma", "--tags", "t1,t2", "--profile", "generation", "--output", str(cap_out), "--json"], "status", "APPENDED"),
        (["--base-dir", str(base_j), "--tier1-sync", "--output", str(cap_out), "--json"], "token_cap", True),
        (["--base-dir", str(base_j), "--consolidate", "--domain", "ARCH", "--threshold", "0.9", "--json"], "merged_count", True),
        (["--base-dir", str(base_j), "--recall", "--domain", "ARCH", "--query", "alpha", "--json"], "results", True),
        (["--base-dir", str(base_j), "--output", str(cap_out), "--json"], "token_cap", True),
    ):
        rc_j = _mem_cli.main(argv)
        parsed = json.loads(capsys.readouterr().out)
        ok_j = (parsed[key] == expected) if isinstance(expected, str) else (key in parsed)
        json_res.append((rc_j, ok_j))

    txt_res: List[Tuple[int, bool]] = []
    for argv, substr in (
        (["--base-dir", str(base_t), "--append", "--domain", "OPS", "--title", "Fix B", "--content", "delta epsilon"], "Episodio salvato"),
        (["--base-dir", str(base_t), "--tier1-sync"], "sincronizzato"),
        (["--base-dir", str(base_t), "--consolidate"], "Consolidamento completato"),
        (["--base-dir", str(base_t), "--recall", "--domain", "OPS", "--query", "delta"], "Fix B"),
        (["--base-dir", str(base_t)], "Ready"),
    ):
        rc_t = _mem_cli.main(argv)
        txt_res.append((rc_t, substr in capsys.readouterr().out))

    with _env_ctx(NK_MODEL_PROFILE="generation"):
        r1 = tmp_path / "r1_cons"
        (r1 / "01_Bug_Diagnostics").mkdir(parents=True)
        m_empty = _mem_core.consolidate_similar_episodes(root=r1)["merged_count"]
        r2 = tmp_path / "r2_cons"
        m2_dir = r2 / "nk_tracking" / "memory_3tier"
        m2_dir.mkdir(parents=True)
        m_empty2 = _mem_core.consolidate_similar_episodes(root=r2)["merged_count"]
        cap_root = _mem_core.sync_tier1_capsule(base_dir=m2_dir)
    return {
        "e2e": (cap1["token_cap"], s2_tup, cp["passed"], ho["envelope"]["baseline_tests"], resumed["status"], resumed["turn"], qbm_chk["verdict"]),
        "cli_json": json_res,
        "cli_txt": txt_res,
        "root_helpers": (m_empty, m_empty2, cap_root["token_cap"] >= 350),
    }


@pytest.mark.integration
def test_c070_e2e_memory_handoff_v2_and_qbm_cross_session(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-070][C-061][C-062] Verifica E2E cross-session Memory 3-Tier, CLI JSON/plain, Handoff V2 e QBM."""
    got = _run_c070_e2e_setup(tmp_path, capsys)
    assert got["e2e"] == (1200, (2, 1, True), True, 98, "RESUMED", 4, "PASS")
    assert got["cli_json"] == [(0, True)] * 5
    assert got["cli_txt"] == [(0, True)] * 5
    assert got["root_helpers"] == (0, 0, True)


def _run_handoff_cli_and_state_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = FakeWorkspaceBuilder.make_hub(tmp_path / "ws_cli")
    proj = FakeWorkspaceBuilder.make_hub(tmp_path / "proj_cli")
    mutex_ok = _handoff_cli.get_repo_batch_mutex_name(ws).startswith("Global\\")
    cp_err = _call_exc_name(_handoff_cli.main, ["--root", str(ws), "--project-root", str(proj), "--checkpoint-turn", "0", "--dry-run"])

    rc_ser_dry = _handoff_cli.main(["--serialize", "--root", str(ws), "--dry-run", "--json"])
    ser_dry = json.loads(capsys.readouterr().out)["lint_result"]["passed"]
    rc_auto_ser = _handoff_cli.main(["--root", str(ws), "--serialize", "--auto-checkpoint", "--json", "--conversation-id", "cli-s1"])
    has_env = "envelope" in json.loads(capsys.readouterr().out)
    out_h = ws / "out_h"
    rc_brief = _handoff_cli.main(["--serialize", "--root", str(ws), "--output-dir", str(out_h), "--persist-brief-id", "IB-20261128-TEST01", "--prompt-text", "Test brief.", "--json"])
    capsys.readouterr()

    rc_cp_dry = _handoff_cli.main(["--root", str(ws), "--checkpoint-turn", "2", "--dry-run"])
    cp_dry_turn = json.loads(capsys.readouterr().out)["turn"]
    rc_turn_bad = _handoff_cli.main(["--root", str(ws), "--turn", "bad"])
    capsys.readouterr()
    rc_cp_res = _handoff_cli.main(["--root", str(ws), "--project-root", str(proj), "--checkpoint-turn", "2", "--resume-from-anchor", "--conversation-id", "c_cl1"])
    res_turn = json.loads(capsys.readouterr().out)["turn"]
    rc_ac = _handoff_cli.main(["--root", str(ws), "--generate-active-context", "--conversation-id", "c_cl1", "--json"])
    ac_status = json.loads(capsys.readouterr().out)["status"]
    rc_pas = _handoff_cli.main(["--root", str(ws), "--serialize", "--mode", "PASSIVE_STANDBY", "--conversation-id", "c_cl1", "--json"])
    pas_env = "envelope" in json.loads(capsys.readouterr().out)
    rc_ac_dry = _handoff_cli.main(["--root", str(ws), "--auto-checkpoint", "--turn", "2", "--dry-run"])
    ac_dry_out = json.loads(capsys.readouterr().out)
    rc_gen_dry = _handoff_cli.main(["--root", str(ws), "--generate-active-context", "--dry-run"])
    gen_dry_ok = json.loads(capsys.readouterr().out)["passed"]
    out_def = ws / "out_def"
    rc_t12 = _handoff_cli.main(["--root", str(ws), "--output-dir", str(out_def), "--compile-state-handoff"])
    t12_out = capsys.readouterr().out

    with _attr_ctx(_handoff_cli, "lint_prompt_text", _fake_lint_fail):
        rc_lf = _handoff_cli.main(["--root", str(ws), "--auto-checkpoint", "--conversation-id", "c_cl2"])
        lf_status = json.loads(capsys.readouterr().out)["status"]
    with _attr_ctx(_handoff_cli, "_check_git_dirty_fast", _fake_git_dirty):
        rc_t11 = _handoff_cli.main(["--root", str(ws), "--output-dir", str(ws / "out_t11"), "--compile-template-11", "--git-stash"])
        t11_out = capsys.readouterr().out

    ws_ss = tmp_path / "ws_ss"
    (ws_ss / ".git").mkdir(parents=True)
    for i in range(18):
        (ws_ss / f"m_{i}.py").write_text(f"V={i}\n", encoding="utf-8")
    h1 = _sh_state._compute_workspace_state_sha256(ws_ss)
    _sh_state._FILE_HASH_MEMO.clear()
    h2 = _sh_state._compute_workspace_state_sha256(ws_ss)
    out_b = ws_ss / "nk_tracking" / "locked.json"
    _sh_state._atomic_commit_bytes(ws_ss, out_b, b'{"x": 1}', already_locked=True)
    stash_dir = tmp_path / "stash_out"
    with _attr_ctx(_sh_state.subprocess, "check_output", _fake_git_check_output), _attr_ctx(_sh_state.subprocess, "call", _fake_git_call):
        dirty, patch_p = _sh_state._check_git_dirty_fast(ws_ss, "git", stash_output_dir=str(stash_dir))
    (ws_ss / ".staging" / "nk_tracking").mkdir(parents=True)
    (ws_ss / ".staging" / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"tests_total": 33, "pass_rate_pct": 100.0}), encoding="utf-8")
    cid = "11111111-2222-3333-4444-555555555555"
    (ws_ss / "nk_tracking" / "sessions" / cid).mkdir(parents=True)
    (ws_ss / "nk_tracking" / "sessions" / cid / "pytest_iso_last.json").write_text(
        json.dumps({"exit_code": 0, "passed": 12, "failed": 0, "errors": 0, "success": True}), encoding="utf-8",
    )
    _, _, _, _, _, f_chk = _sh_engine._build_handoff_payload_and_manifest(
        ws_ss, ws_ss, "c1", "PASSIVE_STANDBY", "TURN_1", "M1",
        [{"repo_id": "R1", "concurrent_writer_detected": True, "anchor_tail_warning": True}],
        [], "IB-1", ["R1"], [],
    )
    return {
        "cli_ser": (mutex_ok, cp_err, rc_ser_dry, ser_dry, rc_auto_ser, has_env, rc_brief, (out_h / "session_handoff_latest.json").is_file()),
        "cli_modes": (rc_cp_dry, cp_dry_turn, rc_turn_bad, rc_cp_res, res_turn, rc_ac, ac_status, rc_pas, pas_env),
        "cli_t12": (rc_ac_dry, ac_dry_out["status"], "active_context" in ac_dry_out, rc_gen_dry, gen_dry_ok, rc_t12, "Template 12" in t12_out or (out_def / "next_session_prompt.md").is_file()),
        "cli_mocks": (rc_lf, lf_status, rc_t11, "nk_session_bootstrap.py" in t11_out),
        "state": (len(h1) == 64, h1 == h2, json.loads(out_b.read_text(encoding="utf-8"))["x"], dirty, patch_p is not None and Path(patch_p).is_file()),
        "sources": (_sh_state.resolve_baseline_verification_source(ws_ss, "c_none")[3], _sh_state.resolve_baseline_verification_source(ws_ss, cid)[:3], f_chk),
    }


@pytest.mark.integration
def test_c063_c091_handoff_cli_all_modes_and_session_state_integration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-063][C-091] Copre tutte le modalita CLI di nk_session_handoff, Template 12, SHA memo, git stash e baseline sources."""
    got = _run_handoff_cli_and_state_setup(tmp_path, capsys)
    assert got["cli_ser"] == (True, "ValueError", 0, True, 0, True, 0, True)
    assert got["cli_modes"] == (0, 2, 2, 0, 2, 0, "GENERATED", 0, True)
    assert got["cli_t12"] == (0, "DRY_RUN", True, 0, True, 0, True)
    assert got["cli_mocks"] == (1, "LINT_FAILED", 0, True)
    assert got["state"] == (True, True, 1, True, True)
    assert got["sources"] == ("DISK_BASELINE_UNVERIFIED_IN_SESSION", (12, 100.0, True), ["CONCURRENT_WRITER:R1", "ANCHOR_WARNING:R1"])


def _run_tt_cli_and_grounding_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "og_ws"
    for d in (ws / "tests", ws / "scripts", ws / "nk_tracking" / "benchmark_suite", ws / ".agents", ws / "nk_genome" / "shards", ws / "nk_genome" / "modules", ws / "nk_genome" / "other", ws / "nk_tracking" / "oracle_holdout"):
        d.mkdir(parents=True)
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    (ws / "tests" / "junk.tmp").write_text("x", encoding="utf-8")
    (ws / "scripts" / "real_mod.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "nk_tracking" / "benchmark_suite" / "b.json").write_text("{}", encoding="utf-8")
    (ws / "nk_genome" / "modules" / "m1.md").write_text("# M1\n", encoding="utf-8")
    (ws / "nk_genome" / "other" / "skip.md").write_text("# Skip\n", encoding="utf-8")
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# PN\n", encoding="utf-8")
    h_py = ws / "nk_tracking" / "oracle_holdout" / "h.py"
    h_py.write_text("assert 1\n", encoding="utf-8")

    hmap = _tt_og._hash_target_files(ws / "tests")
    lk = ws / "nk_tracking" / "oracle_lock.json"
    res_c, rc_c = _tt_og.handle_oracle_lock("create", ws / "tests", lk)
    res_v, rc_v = _tt_og.handle_oracle_lock("verify", ws / "tests", lk)
    res_e, rc_e = _tt_og.handle_oracle_lock("create", tmp_path / "empty_dir", lk)
    cf_res, cf_rc = _tt_og.handle_report_conflict(root=ws, test_a="t1", test_b="t2", reason="conflict", lane_id="L1")
    cf_out, _ = _tt_og.handle_report_conflict(output=tmp_path / "custom_cf.json", test_a="a", test_b="b")

    rep_ok = ws / "rep.md"
    rep_ok.write_text("python scripts/phantom_a.py\n| `phantom_script.py` |\n`phantom_script.py` (rimosso).\n", encoding="utf-8")
    mf_bad = ws / "nk_genome" / "nk_registry_manifest.json"
    mf_bad.write_text("{corrupt_manifest", encoding="utf-8")
    gr_miss = _tt_og.verify_report_grounding(tmp_path / "miss_rep.md")["status"]
    gr_bad_mf = _tt_og.verify_report_grounding(rep_ok, manifest_path=mf_bad)["passed"]

    brain = tmp_path / "brain_26"
    for i in range(26):
        (brain / f"c_{i}" / ".system_generated" / "logs").mkdir(parents=True)
    tr_ok = brain / "c_0" / ".system_generated" / "logs" / "transcript.jsonl"
    tr_ok.write_text(json.dumps({"source": "USER", "content": "hi"}) + "\n", encoding="utf-8")
    disc_ok = _tt_locate.discover_active_main_transcript(brain_dir=brain, max_age_seconds=60.0) == tr_ok.resolve()
    tr_m = brain / "c_1" / ".system_generated" / "logs" / "transcript.jsonl"
    tr_m.write_text(
        json.dumps({"source": "USER", "step_index": 1, "content": "q"}) + "\n\n{bad_json\n"
        + json.dumps({"source": "MODEL", "step_index": 9, "truncated_fields": ["content"], "content": "x", "tool_calls": [{"id": "t1", "name": "read_file", "arguments": {"Path": "a.py"}}]}) + "\n"
        + json.dumps({"source": "TOOL", "call_id": "t1", "output": "done"}) + "\n",
        encoding="utf-8",
    )
    (brain / "c_1" / ".system_generated" / "logs" / "transcript_full.jsonl").write_text(
        json.dumps({"source": "MODEL", "step_index": 9, "content": "full_step_9", "tool_calls": [{"id": "t1", "name": "read_file", "arguments": {"Path": "a.py"}}]}) + "\n", encoding="utf-8",
    )
    recs = _tt_locate.load_transcript_records(tr_m, only_after_last_turn=True, hydrate_truncated=True)
    evs = _tt_locate.parse_transcript_events(tr_m)
    with _sh_const._CURSOR_LOCK:
        _sh_const._TRANSCRIPT_CURSOR_CACHE.update(dict.fromkeys((f"dummy_{i}" for i in range(34)), {"file_size": 1}))
    evict_steps = _tr_cursor.extract_transcript_telemetry_v2(tmp_path / "missing.jsonl")["steps"]

    tr_bad = tmp_path / "tr_bad.jsonl"
    tr_bad.write_text(json.dumps({"source": "MODEL", "tool_calls": [{"name": "write_file", "arguments": {"Path": "NK_Hub/scripts/prod.py"}}]}) + "\n", encoding="utf-8")
    tr_ev = tmp_path / "tr_ev.jsonl"
    tr_ev_txt = json.dumps({"source": "MODEL", "content": "exit_code: 0 5 passed in 0.1s", "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "python -B ok.py"}}]}) + "\n"
    tr_ev.write_text(tr_ev_txt, encoding="utf-8")
    (brain / "cid_ok" / ".system_generated" / "logs").mkdir(parents=True)
    (brain / "cid_ok" / ".system_generated" / "logs" / "transcript.jsonl").write_text(tr_ev_txt, encoding="utf-8")
    rep_cli, mf_cli = tmp_path / "rep_cli.md", tmp_path / "mf_cli.json"
    rep_cli.write_text("# Report\n", encoding="utf-8")
    mf_cli.write_text(json.dumps({"scripts_index": {"real_mod.py": {}}}), encoding="utf-8")
    cmds = (
        ["locate", "--transcript", str(tr_ok)], ["compliance", "--transcript", str(tr_ok)],
        ["compliance", "--transcript", str(tr_bad)], ["compliance", "--conversation-id", "cid_ok", "--brain-dir", str(brain)],
        ["compliance", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path)], ["evidence", "--transcript", str(tr_ev)],
        ["evidence", "--conversation-id", "cid_ok", "--brain-dir", str(brain)],
        ["evidence", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path), "--message", "exit_code: 0"],
        ["evidence", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path)],
        ["oracle-lock", "freeze", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"],
        ["oracle-lock", "verify", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"],
        ["report-conflict", "--root", str(ws), "--lane-id", "L1", "--test-a", "a", "--test-b", "b"],
        ["lint-ears", "--text", "WHEN x THEN system SHALL y"], ["lint-ears", "--file", str(rep_cli)],
        ["verify-grounding", "--report", str(rep_cli), "--manifest", str(mf_cli)],
        ["lint-ste100", "--text", "Questa frase contiene molte parole aggiuntive per superare il limite massimo consentito di venti parole nello standard tecnico senza alcuna eccezione possibile.", "--strict"],
        ["lint-ste100", "--file", str(rep_cli)], ["lint-prompt", "--file", str(rep_cli)],
    )
    cli_rcs: List[int] = []
    for argv in cmds:
        cli_rcs.append(_tt_cli.main(argv))
        capsys.readouterr()
    h_py.write_text("assert 2\n", encoding="utf-8")
    rc_tamper = _tt_cli.main(["oracle-lock", "verify", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"])
    capsys.readouterr()
    return {
        "hmap": ("../scripts/real_mod.py" in hmap, "../nk_genome/modules/m1.md" in hmap, "../nk_genome/PATCH_NOTES.md" not in hmap, "junk.tmp" not in hmap),
        "lock_cf": (rc_c, res_c["passed"], rc_v, res_v["passed"], rc_e, res_e["passed"], cf_rc, cf_res["lane_id"], Path(cf_res["report_path"]).is_file(), Path(cf_out["report_path"]).is_file()),
        "grounding": (gr_miss, gr_bad_mf),
        "locate": (disc_ok, recs[0]["content"], evs[-1]["corr_tool"], _tt_locate.count_transcript_steps(tr_m)[0], evict_steps),
        "cli": (cli_rcs, rc_tamper),
    }


@pytest.mark.integration
def test_c065_c069_transcript_tools_cli_grounding_and_oracle_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-065][C-069] Copre nk_transcript_tools CLI (tutti i subcomandi), oracle grounding, hydration ed eviction."""
    got = _run_tt_cli_and_grounding_setup(tmp_path, capsys)
    assert got["hmap"] == (True, True, True, True)
    assert got["lock_cf"] == (0, True, 0, True, 1, False, 0, "l1", True, True)
    assert got["grounding"] == ("MISSING_REPORT", False)
    assert got["locate"] == (True, "full_step_9", "read_file", 3, 0)
    assert got["cli"] == ([0, 0, 1, 0, 2, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 1, 0, 0], 1)


def _run_qbm_bench_integration_setup(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "mini_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "calc_mod.py").write_text("def add_pos(a: int, b: int) -> int:\n    return a + b if a > 0 else b\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_calc_mod.py").write_text(
        "from scripts.calc_mod import add_pos\n\ndef test_add_pos() -> None:\n    assert add_pos(2, 3) == 5\n    assert add_pos(0, 4) == 4\n",
        encoding="utf-8",
    )
    for sk_dir in (ws / ".agents" / "skills" / "Alpha", ws / ".agents" / "skills" / "Old"):
        sk_dir.mkdir(parents=True)
        (sk_dir / "SKILL.md").write_text("---\nname: Test\n---\n", encoding="utf-8")
    stg_sk = ws / ".staging" / ".agents" / "skills" / "Beta"
    stg_sk.mkdir(parents=True)
    (stg_sk / "SKILL.md").write_text("---\nname: Beta\n---\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/skills/Old/SKILL.md"]), encoding="utf-8")
    live = _qbm_mod.measure_live_pytest_metrics(ws, with_coverage=True, include_staging=True)

    cov_sample = tmp_path / "cov_sample.json"
    cov_sample.write_text(json.dumps({"totals": {"num_statements": 10, "covered_lines": 9, "num_branches": 4, "covered_branches": 3}}), encoding="utf-8")
    cov_bad = tmp_path / "cov_bad.json"
    cov_bad.write_text("{corrupt", encoding="utf-8")
    ext_ok = _qbm_mod._extract_coverage_totals(cov_sample)

    ws_m = tmp_path / "ws_qbm_m"
    (ws_m / "tests").mkdir(parents=True)
    (ws_m / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws_m / "scripts").mkdir(parents=True)
    (ws_m / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws_m / ".staging" / "tests").mkdir(parents=True)
    (ws_m / ".staging" / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws_m / ".staging" / "scripts").mkdir(parents=True)
    (ws_m / ".staging" / "scripts" / "stg.py").write_text("Y = 2\n", encoding="utf-8")
    (ws_m / ".staging" / ".deleted_files.json").write_text('{"deleted_files": ["scripts/del.py"]}', encoding="utf-8")
    mir_run = tmp_path / "mir_run" / "ws"
    (mir_run / ".staging" / "x").mkdir(parents=True)
    (mir_run / "tests").mkdir(parents=True)
    (mir_run / "tests" / "test_one.py").write_text("assert True\n", encoding="utf-8")

    with _attr_ctx(_qbm_mod, "subprocess", _FakeSubprocess("4 passed in 0.12s")), _attr_ctx(_qbm_bench, "is_temp_workspace", _fake_is_real_ws), _attr_ctx(_qbm_bench, "mirror_workspace_to_nvme", _FakeMirrorFn(mir_run)):
        live_prod = _qbm_bench.measure_live_pytest_metrics(ws_m, include_staging=False)
    with _attr_ctx(_qbm_bench, "should_use_parallel_shards", _FakeShardSequence()), _attr_ctx(_qbm_bench, "run_parallel_pytest_shards", _fake_parallel_shards_ok):
        par_none = _qbm_bench._run_qbm_parallel_nvme(tmp_path, {}, False)
        par_res = _qbm_bench._run_qbm_parallel_nvme(tmp_path, {}, True)
    s_res = _qbm_bench._run_qbm_single_nvme(tmp_path, ["tests"], {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, True, _FakeSubprocess("3 passed in 0.1s"))
    mir_s = tmp_path / "mir_strip"
    (mir_s / ".staging" / "x").mkdir(parents=True)
    _qbm_bench._strip_mirror_staging_for_prod(None)
    _qbm_bench._strip_mirror_staging_for_prod(mir_s)

    return {
        "live": (live["total_golden_tests"], live["unit_tests_passed"], live["pass_rate_pct"], live["skills_audited"], live["statement_coverage_pct"], live["true_branch_coverage_pct"]),
        "cov": (ext_ok["statement_coverage_pct"], ext_ok["true_branch_coverage_pct"], _qbm_mod._extract_coverage_totals(cov_bad)),
        "overlay": ("scripts/stg.py" in _qbm_bench._collect_overlay_py_scripts(ws_m, ws_m / ".staging", {"scripts/del.py"}), "test_a.py" in _qbm_bench._collect_overlay_tests(ws_m, {"tests/test_a.py"}, stg_dir=ws_m / ".staging")),
        "nvme": (live_prod["unit_tests_passed"], (mir_s / ".staging" / ".gitkeep").is_file(), par_none, par_res[0]["passed"] if par_res else -1, s_res[0]["passed"]),
    }


@pytest.mark.integration
def test_c068_c090_qbm_nvme_benchmark_runner_and_parallel_integration(tmp_path: Path) -> None:
    """[C-068][C-090] Copre benchmark_runner live coverage JSON, skills overlay, NVMe mirror, parallel e single shards."""
    got = _run_qbm_bench_integration_setup(tmp_path)
    assert got["live"] == (1, 1, 100.0, 2, 100.0, 100.0)
    assert got["cov"] == (90.0, 75.0, {})
    assert got["overlay"] == (True, True)
    assert got["nvme"] == (4, True, None, 2, 3)


def _run_qbm_cli_and_oracle_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    gov_auth = importlib.import_module("_internal.win32_2pc_engine.governance_auth")
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    mj = json.dumps(make_qbm_12_metrics(105, 91.0, 91.0, 81.0))

    with _attr_ctx(sys, "argv", ["quality_baseline_manager.py", "check", "--file", str(bp), "--metrics", mj, "--json"]):
        rc1 = _qbm_cli.main()
        out1 = json.loads(capsys.readouterr().out)
    with _attr_ctx(sys, "argv", ["quality_baseline_manager.py", "update", "--file", str(bp), "--metrics", mj, "--reason", "test", "--json"]):
        rc2 = _qbm_cli.main()
        out2 = json.loads(capsys.readouterr().out)
    fake_runner = FakeQbmRunner(make_qbm_12_metrics(105, 91.0, 91.0, 81.0))
    with _attr_ctx(_qbm_mod, "measure_live_pytest_metrics", fake_runner), _attr_ctx(sys, "argv", ["quality_baseline_manager.py", "recalibrate", "--file", str(bp), "--live", "--reason", "live", "--json"]):
        rc3 = _qbm_cli.main()
        out3 = json.loads(capsys.readouterr().out)

    p = _qbm_cli._build_cli_parser()
    with _attr_ctx(sys, "argv", ["quality_baseline_manager.py", "unknown_cmd"]):
        rc_unk = _qbm_cli.main()
    rc_confl = _qbm_cli._parse_qbm_cli_action(p.parse_args(["--check-only", "--update", "{}"]))[1]
    rc_auth = _qbm_cli._check_cli_ratchet_auth(p.parse_args(["check", "--allow-ratchet-down", "--metrics", mj]), "check")
    rc_nan = _qbm_cli._resolve_metrics_for_cli(p.parse_args(["check", "--file", str(bp), "--metrics", '{"x": NaN}']), "check", str(bp))[2]
    with _attr_ctx(_qbm_mod, "measure_live_pytest_metrics", FakeQbmRunner(fail_mode=True)), _attr_ctx(sys, "argv", ["quality_baseline_manager.py", "recalibrate", "--file", str(bp), "--live", "--with-coverage"]):
        rc_lfail = _qbm_cli.main()
    capsys.readouterr()

    bp2 = tmp_path / "ratchet_ws" / "nk_tracking" / "quality_baseline.json"
    bp2.parent.mkdir(parents=True)
    bp2.write_text(json.dumps({"unit_tests_passed": 99, "pass_rate_pct": 100.0, "per_grid_counts": {"G1": 1}, "hallucination_rate": 99.0}), encoding="utf-8")
    upd_flat = _qbm_mod.update_baseline_metrics(str(bp2), {**make_qbm_12_metrics(101, 91.0, 91.0, 81.0), "per_grid_counts": {"G1": 1}, "hallucination_rate": 99.0})
    saved_flat = json.loads(bp2.read_text(encoding="utf-8"))
    cas_rej = _qbm_mod.update_baseline_metrics(str(bp2), make_qbm_12_metrics(102, 92.0, 92.0, 82.0), expected_baseline_sha256="0" * 64)
    with _env_ctx(NK_GOVERNANCE_HMAC_KEY_PATH=str(tmp_path / "hmac.key"), NK_GOVERNANCE_NONCE_STORE_PATH=str(tmp_path / "nonces.json")):
        gov_auth.ensure_governance_hmac_key()
        rec_tok_rej = _qbm_mod.recalibrate_baseline(str(bp2), target_golden_tests=95, allow_ratchet_down=True, governance_token="bad_tok", require_governance_auth=True)["status"]
    nan_exc = _call_exc_name(_qbm_const._atomic_write_baseline, str(tmp_path / "nan.json"), {"v": float("nan")})

    ws_lk = FakeWorkspaceBuilder.make_hub(tmp_path / "ws_lock")
    bl_lk = ws_lk / "nk_tracking" / "quality_baseline.json"
    bl_lk.write_text("{}", encoding="utf-8")
    lk_f = ws_lk / "nk_tracking" / "oracle_lock.json"
    c_miss = _qbm_const._verify_oracle_lock_coherence(str(bl_lk), require_lock=True)[0]["message"]
    lk_f.write_text("[]", encoding="utf-8")
    c_inv = _qbm_const._verify_oracle_lock_coherence(str(bl_lk))[0]["current_value"]
    lk_f.write_text("{}", encoding="utf-8")
    c_emp = _qbm_const._verify_oracle_lock_coherence(str(bl_lk))[0]["current_value"]
    (ws_lk / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    sha_ok = hashlib.sha256(b"def test_x():\n    assert True\n").hexdigest()
    comb_ok = hashlib.sha256(json.dumps({"test_x.py": sha_ok}, sort_keys=True).encode()).hexdigest()
    lk_f.write_text(json.dumps({"target": str(ws_lk / "tests"), "files": {"test_x.py": sha_ok}, "combined_sha256": comb_ok}), encoding="utf-8")
    anoms_hub = _qbm_const._verify_oracle_lock_coherence(str(bl_lk), require_lock=True)
    lk_f.write_text(json.dumps({"target": str(ws_lk / "tests"), "files": {"test_x.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    c_mism = _qbm_const._verify_oracle_lock_coherence(str(bl_lk))[0]["message"]
    lk_f.write_text(json.dumps({"target": str(ws_lk / "tests"), "files": {"test_x.py": sha_ok}, "combined_sha256": "0" * 64}), encoding="utf-8")
    c_comb = _qbm_const._verify_oracle_lock_coherence(str(bl_lk))[0]["message"]
    lk_f.write_text("{bad", encoding="utf-8")
    c_err = _qbm_const._verify_oracle_lock_coherence(str(bl_lk))[0]["current_value"]

    return {
        "cli_ok": (rc1, out1["verdict"], rc2, out2["status"], rc3, out3["status"], len(fake_runner.calls)),
        "cli_err": (rc_unk, rc_confl, rc_auth, rc_nan, rc_lfail),
        "ratchet": (upd_flat["status"], "per_grid_counts" in saved_flat["metrics"], cas_rej["status"], rec_tok_rej, nan_exc),
        "locks": ("mancante" in c_miss, c_inv, c_emp, any("oracle_lock_holdout.json" in str(a.get("field")) for a in anoms_hub), "Mismatch SHA-256" in c_mism, c_comb.startswith("Mismatch combined"), c_err.startswith("ERROR:")),
    }


@pytest.mark.integration
def test_c066_c067_c069_qbm_cli_ratchet_and_oracle_lock_integration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-066][C-067][C-069] Copre QBM CLI (check/update/recalibrate/fail-gates), ratchet CAS e coerenza oracle locks."""
    got = _run_qbm_cli_and_oracle_setup(tmp_path, capsys)
    assert got["cli_ok"] == (0, "PASS", 0, "UPDATED", 0, "UPDATED", 1)
    assert got["cli_err"] == (1, 1, 1, 1, 1)
    assert got["ratchet"] == ("UPDATED", False, "REJECTED", "REJECTED", "ValueError")
    assert got["locks"] == (True, "INVALID_ROOT", "EMPTY", True, True, True, True)
