# -*- coding: utf-8 -*-
"""
Suite Integration Grid-7 G6 Consolidata (C-061..C-070, C-090, C-091):
QBM Benchmark Runner, Skill Golden Evals, CLI, Transcript Grounding e E2E Cross-Session.
Modulo: tests/test_g6_integration.py.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import pytest
from conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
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

_DOM04_SKILL_REFS: Dict[str, str] = {
    "NK-Security-Auditor": "references/mode_sast_audit.md",
    "NK-Oracle-Evaluator": "references/mode_oracle_gate.md",
}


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


class _FakeGitSubprocess:
    """Stub pure-stdlib per git status/diff in _check_git_dirty_fast."""

    DEVNULL = -1

    def check_output(self, *_a: Any, **_kw: Any) -> str:
        return " M x.py\n"

    def call(self, *_a: Any, **_kw: Any) -> int:
        return 0


class _FakeShardSequence:
    """Restituisce prima [] e poi una lista shard pytest deterministica."""

    def __init__(self) -> None:
        self._calls = 0

    def __call__(self, *_a: Any, **_k: Any) -> List[str]:
        self._calls += 1
        return [] if self._calls == 1 else ["tests/test_a.py"]


def _resolve_overlay_path(rel_path: str) -> Path:
    stg = WORKSPACE_ROOT / ".staging" / rel_path
    return stg if stg.is_file() else WORKSPACE_ROOT / rel_path


def _load_overlay_json(rel_path: str) -> Dict[str, Any]:
    return json.loads(_resolve_overlay_path(rel_path).read_text(encoding="utf-8"))


def _collect_all_skill_errs(skill_specs: List[Dict[str, Any]], g_inv: Dict[str, Any]) -> List[str]:
    return [e for sp in skill_specs for e in _check_skill_contract_errs(sp, g_inv)]


def _exec_mem_cli_cmds(
    cmds_json: Tuple[List[str], ...], cmds_txt: Tuple[Tuple[List[str], str], ...], read_out: Callable[[], str],
) -> Tuple[bool, bool]:
    ok_j = all(_mem_cli.main(argv) == 0 and bool(json.loads(read_out())) for argv in cmds_json)
    ok_t = all(_mem_cli.main(argv) == 0 and sub in read_out() for argv, sub in cmds_txt)
    return ok_j, ok_t


def _parse_fm_meta(content: str) -> Dict[str, Any]:
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return {"version": "", "tools": []}
    version, tools, in_tools = "", [], False
    for raw in lines[1:]:
        s = raw.strip()
        if s == "---":
            break
        in_tools = in_tools and (s.startswith("- ") or not s or s.startswith("#"))
        if in_tools and s.startswith("- "):
            tools.append(s[2:].strip().strip("\"'"))
        elif m_v := re.match(r"^version\s*:\s*['\"]?([^'\"]+)['\"]?\s*$", s):
            version = m_v.group(1).strip()
        elif s.startswith("tools:"):
            rhs = s.split(":", 1)[1].strip()
            tools.extend(p.strip().strip("\"'") for p in rhs[1:-1].split(",") if p.strip()) if rhs.startswith("[") else None
            in_tools = not rhs
    return {"version": version, "tools": tools}


def _strip_fm_and_code(content: str) -> str:
    text = re.sub(r"^---\s*\n.*?\n---\s*\n", "", content, count=1, flags=re.DOTALL)
    return re.sub(r"`[^`\n]+`", "", re.sub(r"```.*?```", "", text, flags=re.DOTALL))


_CAPABILITY_EVIDENCE_TOKENS: Dict[str, str] = {
    "scamper_ideation": "scamper",
    "generative_ui_contract": "generative_ui",
    "madr_lite_adr": "madr-lite",
    "spec_rsi_loop": "spec_rsi",
    "karpathy_discipline": "karpathy",
    "staging_lane_writes": ".staging/lanes/",
    "ste100_forge": "ste100",
    "code_rsi_loop": "code_rsi",
    "readonly_sast_dast": "mode_sast_audit.md",
    "appsec_doctor": "nk_appsec_doctor.py",
    "ochiai_rca": "sbfl",
    "zero_retry_auditor": "0 / 0 / 0",
    "oracle_6_gate": "mode_oracle_gate.md",
    "rsi_workflow_panel": "rsi_loop.py",
    "intake_traceability": "--intake-trace",
    "genome_memory_sync": "nk_registry_manifest.json",
    "madr_decisions_log": "decisions.md",
    "patch_notes_changelog": "patch_notes.md",
    "handoff_serialize": "--serialize",
    "dashboard_onboarding": "[0]",
    "four_workflow_routing": "/swarm",
    "handoff_gate_pack": "--serialize",
    "rsi_gate_convergence": "rsi_loop.py",
}


def _check_skill_contract_errs(spec: Dict[str, Any], g_inv: Dict[str, Any]) -> List[str]:
    content = _resolve_overlay_path(spec["skill_path"]).read_text(encoding="utf-8")
    meta, errs = _parse_fm_meta(content), []
    req_ver = str(g_inv["required_version_tag"])
    if meta["version"] != req_ver or req_ver not in content or str(g_inv["required_section"]) not in content:
        errs.append(f"{spec['name']}: version/section mismatch")
    tools_set = set(meta["tools"])
    if not set(spec.get("required_tools", ())).issubset(tools_set) or (set(spec.get("forbidden_tools", ())) & tools_set):
        errs.append(f"{spec['name']}: tools contract mismatch")
    caps = tuple(spec.get("required_capabilities", ()))
    low_content = content.lower()
    if len(caps) < 3 or any(tag not in content for tag in ("<strict_boundaries>", "</strict_boundaries>", "<directive>", "</directive>")) or spec["name"] not in content:
        errs.append(f"{spec['name']}: missing required_capabilities or structure")
    for cap in caps:
        tok = _CAPABILITY_EVIDENCE_TOKENS.get(str(cap), str(cap).split("_", 1)[0].lower())
        if tok not in low_content:
            errs.append(f"{spec['name']}: missing capability evidence {cap}")
    if g_inv.get("forbid_spaced_dashes", True) and any(d in _strip_fm_and_code(content) for d in (" \u2014 ", " \u2013 ")):
        errs.append(f"{spec['name']}: spaced dash")
    ste = _tr_mod.verify_ste100_compliance(content, max_sentence_words=int(g_inv.get("max_sentence_words", 25)))
    return errs + ([] if ste["passed"] is True else [f"{spec['name']}: ste100 {ste.get('violations')}"])


def _check_dom_shards_and_refs_errs(skill_specs: List[Dict[str, Any]]) -> List[str]:
    stg_s, prod_s = WORKSPACE_ROOT / ".staging" / "nk_genome" / "shards", WORKSPACE_ROOT / "nk_genome" / "shards"
    valid_m, errs = {"mode_a", "mode_b", "mode_c", "mode_d"}, []
    for sf in sorted((stg_s if stg_s.is_dir() else prod_s).glob("DOM-*.json")):
        data = json.loads(sf.read_text(encoding="utf-8"))
        tbl = data.get("intent_dispatch_table", {})
        modes = [r[1] for r in tbl["_routes"]] if "_routes" in tbl else [v[1] if isinstance(v, list) else v for v in tbl.values()]
        if sf.stat().st_size > 4700 or any(m not in valid_m for m in modes):
            errs.append(sf.name)
    s_map = {s["name"]: s for s in skill_specs}
    for s_name, ref_rel in sorted(_DOM04_SKILL_REFS.items()):
        sk_txt = _resolve_overlay_path(s_map[s_name]["skill_path"]).read_text(encoding="utf-8")
        ref_f = _resolve_overlay_path(f".agents/skills/{s_name}/{ref_rel}")
        ref_txt = ref_f.read_text(encoding="utf-8") if ref_f.is_file() else ""
        ste_ok = bool(ref_txt) and _tr_mod.verify_ste100_compliance(ref_txt, max_sentence_words=25)["passed"]
        if s_map[s_name].get("retry_caps") != [0, 0, 0] or len(sk_txt.splitlines()) > 40 or "0 / 0 / 0" not in sk_txt or len(ref_txt.splitlines()) > 25 or not ste_ok:
            errs.append(f"{s_name}/{ref_rel}")
    return errs


def test_skill_evals_golden_set_and_contracts() -> None:
    """[C-069] Preserva verifiche Zero-Mock di skill_golden_eval_set.json, shards DOM, JIT refs e QBM constants."""
    eval_cfg = _load_overlay_json("tests/evals/skill_golden_eval_set.json")
    skill_specs: List[Dict[str, Any]] = list(eval_cfg.get("skills", []))
    names = {s["name"] for s in skill_specs}
    skill_errs = _collect_all_skill_errs(skill_specs, eval_cfg["global_invariants"])
    shard_errs = _check_dom_shards_and_refs_errs(skill_specs)

    assert len(skill_specs) == 6 and "NK-Orchestrator" in names and "NK-Oracle-Evaluator" in names
    assert skill_errs == [] and shard_errs == []
    assert (len(_qbm_const.REQUIRED_RATCHET_KEYS), _qbm_const.MIN_GOLDEN_TESTS_FLOOR, _qbm_const.GRID_GOLDEN_FLOOR, _qbm_const.MAX_TESTS_PER_GRID, _qbm_const.MAX_P0_TESTS, _qbm_const.MAX_TOTAL_TESTS_CEIL) == (13, 93, 35, 150, 30, 1050)
    assert _qbm_const.resolve_effective_floors(None, {"grid_mode": True}) == (93, 85.0, 75.0, False)
    assert _qbm_const.resolve_effective_floors(str(WORKSPACE_ROOT / "nk_tracking" / "quality_baseline.json"), {}) == (35, 55.0, 45.0, True)
    assert (_qbm_const._is_hex_sha256("a" * 64), _qbm_const._is_hex_sha256("invalid")) == (True, False)


@pytest.mark.integration
def test_g6_w4_agents_diet_and_ste100_contract() -> None:
    """[C-065][C-069] Verifica contratto Wave 4: 6 skill, 4 sub-agenti, 2 profili, budget .agents/, STE100 e dispatch table."""
    eco_audits = importlib.import_module("_internal.rsi_convergence_engine.eco_audits")
    reg_core = importlib.import_module("_internal.nk_session_handoff.registry_core")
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
    agents = {entry["primary_agent"] for entry in reg_core.NKRegistryIndexer(workspace_root=WORKSPACE_ROOT).build_intent_dispatch_table().values()}

    assert sorted(sat["profiles"].keys()) == ["generation", "standard"]
    assert (len(md_files), total_bytes <= 26_000, always_bytes <= 6_500) == (19, True, True)
    assert ste_flags == (False, False, True)
    assert "NK-Ideator" not in agents
    assert {"NK-Orchestrator", "NK-System-Architect", "NK-Python-Async-Builder", "NK-Security-Auditor", "NK-Oracle-Evaluator", "NK-Scribe-Memory"}.issubset(agents)


@pytest.mark.integration
def test_c070_e2e_memory_handoff_v2_and_qbm_cross_session(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-070][C-061][C-062] Verifica E2E cross-session Memory 3-Tier, CLI JSON/plain, Handoff V2 e QBM."""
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
    cmds_json = (
        ["--base-dir", str(base_j), "--append", "--domain", "ARCH", "--title", "Pattern A", "--content", "alpha beta gamma", "--tags", "t1,t2", "--profile", "generation", "--output", str(cap_out), "--json"],
        ["--base-dir", str(base_j), "--tier1-sync", "--output", str(cap_out), "--json"],
        ["--base-dir", str(base_j), "--consolidate", "--domain", "ARCH", "--threshold", "0.9", "--json"],
        ["--base-dir", str(base_j), "--recall", "--domain", "ARCH", "--query", "alpha", "--json"],
        ["--base-dir", str(base_j), "--output", str(cap_out), "--json"],
    )
    cmds_txt = (
        (["--base-dir", str(base_t), "--append", "--domain", "OPS", "--title", "Fix B", "--content", "delta epsilon"], "Episodio salvato"),
        (["--base-dir", str(base_t), "--tier1-sync"], "sincronizzato"),
        (["--base-dir", str(base_t), "--consolidate"], "Consolidamento completato"),
        (["--base-dir", str(base_t), "--recall", "--domain", "OPS", "--query", "delta"], "Fix B"),
        (["--base-dir", str(base_t)], "Ready"),
    )
    ok_j, ok_t = _exec_mem_cli_cmds(cmds_json, cmds_txt, lambda: capsys.readouterr().out)

    r1, r2 = tmp_path / "r1_cons", tmp_path / "r2_cons"
    (r1 / "01_Bug_Diagnostics").mkdir(parents=True)
    m2_dir = r2 / "nk_tracking" / "memory_3tier"
    m2_dir.mkdir(parents=True)
    assert s2_tup == (2, 1, True)
    assert (ok_j, ok_t, cap1["token_cap"], cp["passed"], ho["envelope"]["baseline_tests"]) == (True, True, 1200, True, 98)
    assert (resumed["status"], resumed["turn"], qbm_chk["verdict"], _mem_core.consolidate_similar_episodes(root=r1)["merged_count"], _mem_core.consolidate_similar_episodes(root=r2)["merged_count"], _mem_core.sync_tier1_capsule(base_dir=m2_dir)["token_cap"] >= 350) == ("RESUMED", 4, "PASS", 0, 0, True)


@pytest.mark.integration
def test_c063_c091_handoff_cli_all_modes_integration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-063][C-091] Copre tutte le modalita CLI di nk_session_handoff e Template 11/12."""
    monkeypatch.setenv("NK_HOST_APP_DIR", str(tmp_path / "iso_host_app"))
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

    monkeypatch.setattr(_handoff_cli, "lint_prompt_text", lambda *_a, **_k: ({"passed": False, "violations_count": 1}, 1))
    rc_lf = _handoff_cli.main(["--root", str(ws), "--auto-checkpoint", "--conversation-id", "c_cl2"])
    lf_status = json.loads(capsys.readouterr().out)["status"]
    monkeypatch.setattr(_handoff_cli, "_check_git_dirty_fast", lambda *_a, **_k: (True, "s.patch"))
    rc_t11 = _handoff_cli.main(["--root", str(ws), "--output-dir", str(ws / "out_t11"), "--compile-template-11", "--git-stash"])
    t11_out = capsys.readouterr().out

    rc_mem = _handoff_cli.main(["--root", str(ws), "--memory", "--base-dir", str(tmp_path / "m_hcli"), "--recall", "--query", "x", "--profile", "generation", "--json"])
    rc_reg = _handoff_cli.main(["--root", str(ws), "--sync-registry", "--verify-registry", "--json"])
    rc_cmp = _handoff_cli.main(["--root", str(ws), "--compact-checkpoint", "--dry-run", "--json"])
    capsys.readouterr()

    rcs_ok = all((*(r == 0 for r in (rc_ser_dry, rc_auto_ser, rc_brief, rc_cp_dry, rc_cp_res, rc_ac, rc_pas, rc_ac_dry, rc_gen_dry, rc_t12, rc_t11, rc_mem, rc_cmp)), rc_reg in (0, 1)))
    assert (rcs_ok, mutex_ok, cp_err, ser_dry, has_env) == (True, True, "ValueError", True, True)
    assert ((out_h / "session_handoff_latest.json").is_file(), cp_dry_turn, rc_turn_bad, res_turn, ac_status) == (True, 2, 2, 2, "GENERATED")
    assert (pas_env, ac_dry_out["status"], gen_dry_ok, rc_lf, lf_status) == (True, "DRY_RUN", True, 1, "LINT_FAILED")


@pytest.mark.integration
def test_c063_c091_handoff_session_state_sha_and_sources_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-063][C-091] Copre SHA memo, atomic_commit, git stash _check_git_dirty_fast e baseline sources."""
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
    monkeypatch.setattr(_sh_state, "subprocess", _FakeGitSubprocess())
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
    assert (len(h1) == 64, h1 == h2, json.loads(out_b.read_text(encoding="utf-8"))["x"], dirty, patch_p is not None and Path(patch_p).is_file()) == (True, True, 1, True, True)
    assert (_sh_state.resolve_baseline_verification_source(ws_ss, "c_none")[3], _sh_state.resolve_baseline_verification_source(ws_ss, cid)[:3], f_chk) == ("DISK_BASELINE_UNVERIFIED_IN_SESSION", (12, 100.0, True), ["CONCURRENT_WRITER:R1", "ANCHOR_WARNING:R1"])


@pytest.mark.integration
def test_c065_c069_transcript_tools_grounding_and_locate_integration(tmp_path: Path) -> None:
    """[C-065][C-069] Copre oracle lock, report_conflict, grounding, discovery, hydration ed eviction."""
    ws = tmp_path / "og_ws"
    for d in ("tests", "scripts", "nk_tracking/benchmark_suite", ".agents", "nk_genome/shards", "nk_genome/modules", "nk_genome/other", "nk_tracking/oracle_holdout"):
        (ws / d).mkdir(parents=True)
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    (ws / "tests" / "junk.tmp").write_text("x", encoding="utf-8")
    (ws / "scripts" / "real_mod.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "nk_tracking" / "benchmark_suite" / "b.json").write_text("{}", encoding="utf-8")
    (ws / "nk_genome" / "modules" / "m1.md").write_text("# M1\n", encoding="utf-8")
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# PN\n", encoding="utf-8")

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
    gr_miss, gr_bad_mf = _tt_og.verify_report_grounding(tmp_path / "miss_rep.md")["status"], _tt_og.verify_report_grounding(rep_ok, manifest_path=mf_bad)["passed"]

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

    assert (rc_c, res_c["passed"], rc_v, rc_e, res_e["passed"], set(hmap.keys()) == {"test_a.py"}) == (0, True, 0, 1, False, True)
    assert (cf_rc, Path(cf_res["report_path"]).is_file(), gr_miss, gr_bad_mf) == (0, True, "MISSING_REPORT", False)
    assert (disc_ok, recs[0]["content"], evs[-1]["corr_tool"], evict_steps) == (True, "full_step_9", "read_file", 0)


@pytest.mark.integration
def test_c065_c069_transcript_tools_cli_subcommands_integration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-065][C-069] Copre tutti i subcomandi CLI di nk_transcript_tools e tamper detection oracle lock."""
    ws = tmp_path / "og_cli_ws"
    for d in ("tests", "scripts", "nk_tracking/oracle_holdout"):
        (ws / d).mkdir(parents=True)
    (ws / "scripts" / "real_mod.py").write_text("X = 1\n", encoding="utf-8")
    h_py = ws / "nk_tracking" / "oracle_holdout" / "h.py"
    h_py.write_text("assert 1\n", encoding="utf-8")
    brain = tmp_path / "brain_cli"
    (brain / "cid_ok" / ".system_generated" / "logs").mkdir(parents=True)
    tr_ok = brain / "cid_ok" / ".system_generated" / "logs" / "transcript.jsonl"
    tr_ok.write_text(json.dumps({"source": "MODEL", "content": "exit_code: 0 5 passed in 0.1s", "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "python -B ok.py"}}]}) + "\n", encoding="utf-8")
    tr_bad = tmp_path / "tr_bad.jsonl"
    tr_bad.write_text(json.dumps({"source": "MODEL", "tool_calls": [{"name": "write_file", "arguments": {"Path": "NK_Hub/scripts/prod.py"}}]}) + "\n", encoding="utf-8")
    rep_cli, mf_cli = tmp_path / "rep_cli.md", tmp_path / "mf_cli.json"
    rep_cli.write_text("# Report\n", encoding="utf-8")
    mf_cli.write_text(json.dumps({"scripts_index": {"real_mod.py": {}}}), encoding="utf-8")
    cmds = (
        ["locate", "--transcript", str(tr_ok)], ["compliance", "--transcript", str(tr_ok)],
        ["compliance", "--transcript", str(tr_bad)], ["compliance", "--conversation-id", "cid_ok", "--brain-dir", str(brain)],
        ["compliance", "--conversation-id", "missing_cid", "--brain-dir", str(tmp_path)], ["evidence", "--transcript", str(tr_ok)],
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
    cli_rcs = [(_tt_cli.main(argv), capsys.readouterr())[0] for argv in cmds]
    h_py.write_text("assert 2\n", encoding="utf-8")
    rc_tamper = _tt_cli.main(["oracle-lock", "verify", "--root", str(ws), "--lock-file", "nk_tracking/oracle_lock_holdout.json"])
    capsys.readouterr()

    assert (cli_rcs[2], cli_rcs[4], cli_rcs[8], cli_rcs[15], rc_tamper) == (1, 2, 2, 1, 1)
    assert all(cli_rcs[i] == 0 for i in range(18) if i not in (2, 4, 8, 15))


@pytest.mark.integration
def test_c068_c090_qbm_nvme_benchmark_runner_and_parallel_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-068][C-090] Copre benchmark_runner live coverage JSON, skills overlay, NVMe mirror, parallel e single shards."""
    ws = tmp_path / "mini_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "calc_mod.py").write_text("def add_pos(a: int, b: int) -> int:\n    return a + b if a > 0 else b\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_calc_mod.py").write_text("from scripts.calc_mod import add_pos\n\ndef test_add_pos() -> None:\n    assert add_pos(2, 3) == 5\n    assert add_pos(0, 4) == 4\n", encoding="utf-8")
    for sk_dir in (ws / ".agents" / "skills" / "Alpha", ws / ".agents" / "skills" / "Old"):
        sk_dir.mkdir(parents=True)
        (sk_dir / "SKILL.md").write_text("---\nname: Test\n---\n", encoding="utf-8")
    stg_sk = ws / ".staging" / ".agents" / "skills" / "Beta"
    stg_sk.mkdir(parents=True)
    (stg_sk / "SKILL.md").write_text("---\nname: Beta\n---\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/skills/Old/SKILL.md"]), encoding="utf-8")
    live = _qbm_mod.measure_live_pytest_metrics(ws, with_coverage=True, include_staging=True)

    cov_sample, cov_bad = tmp_path / "cov_sample.json", tmp_path / "cov_bad.json"
    cov_sample.write_text(json.dumps({"totals": {"num_statements": 10, "covered_lines": 9, "num_branches": 4, "covered_branches": 3}}), encoding="utf-8")
    cov_bad.write_text("{corrupt", encoding="utf-8")
    ext_ok = _qbm_mod._extract_coverage_totals(cov_sample)

    ws_m = tmp_path / "ws_qbm_m"
    for rel in ("tests", "scripts", ".staging/tests", ".staging/scripts"):
        (ws_m / rel).mkdir(parents=True)
    (ws_m / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws_m / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws_m / ".staging" / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ws_m / ".staging" / "scripts" / "stg.py").write_text("Y = 2\n", encoding="utf-8")
    (ws_m / ".staging" / ".deleted_files.json").write_text('{"deleted_files": ["scripts/del.py"]}', encoding="utf-8")

    monkeypatch.setattr(_qbm_mod, "subprocess", _FakeSubprocess("1 passed in 0.05s"))
    live_prod = _qbm_bench.measure_live_pytest_metrics(ws_m, include_staging=False, is_temp_fn=lambda _p: False)
    monkeypatch.setattr(_qbm_bench, "should_use_parallel_shards", _FakeShardSequence())
    monkeypatch.setattr(_qbm_bench, "run_parallel_pytest_shards", lambda **kw: {"log_text": {True: "0 passed", False: "2 passed in 0.1s"}[kw["mirror_root"] == tmp_path.parent], "duration_s": 0.2, "rc": 0})
    par_none = _qbm_bench._run_qbm_parallel_nvme(tmp_path, {}, False)
    par_res = _qbm_bench._run_qbm_parallel_nvme(tmp_path, {}, True)
    s_res = _qbm_bench._run_qbm_single_nvme(tmp_path, ["tests"], {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, True, _FakeSubprocess("3 passed in 0.1s"))
    mir_s = tmp_path / "mir_strip"
    (mir_s / ".staging" / "x").mkdir(parents=True)
    _qbm_bench._strip_mirror_staging_for_prod(None)
    _qbm_bench._strip_mirror_staging_for_prod(mir_s)

    assert (live["total_golden_tests"], live["unit_tests_passed"], live["skills_audited"], live["statement_coverage_pct"], live["true_branch_coverage_pct"]) == (1, 1, 2, 100.0, 100.0)
    assert (ext_ok["statement_coverage_pct"], ext_ok["true_branch_coverage_pct"], _qbm_mod._extract_coverage_totals(cov_bad)) == (90.0, 75.0, {})
    assert ("scripts/stg.py" in _qbm_bench._collect_overlay_py_scripts(ws_m, ws_m / ".staging", {"scripts/del.py"}), "test_a.py" in _qbm_bench._collect_overlay_tests(ws_m, {"tests/test_a.py"}, stg_dir=ws_m / ".staging")) == (True, True)
    assert (live_prod["unit_tests_passed"], (mir_s / ".staging" / ".gitkeep").is_file(), par_none, par_res[0]["passed"], s_res[0]["passed"]) == (1, True, None, 2, 3)


@pytest.mark.integration
def test_c066_c067_qbm_cli_and_ratchet_cas_integration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, isolated_ex06_root: Path,
) -> None:
    """[C-066][C-067] Copre QBM CLI (check/update/recalibrate/fail-gates) e ratchet CAS/auth."""
    _ = isolated_ex06_root
    gov_auth = importlib.import_module("_internal.win32_2pc_engine.governance_auth")
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    mj = json.dumps(make_qbm_12_metrics(105, 91.0, 91.0, 81.0))

    rc1, out1_s, _ = call_script_main_captured(_qbm_mod, ["check", "--file", str(bp), "--metrics", mj, "--json"])
    rc2, out2_s, _ = call_script_main_captured(_qbm_mod, ["update", "--file", str(bp), "--metrics", mj, "--reason", "test", "--json"])
    fake_runner = FakeQbmRunner(make_qbm_12_metrics(105, 91.0, 91.0, 81.0))
    monkeypatch.setattr(_qbm_mod, "measure_live_pytest_metrics", fake_runner)
    rc3, out3_s, _ = call_script_main_captured(_qbm_mod, ["recalibrate", "--file", str(bp), "--live", "--reason", "live", "--json"])

    p = _qbm_cli._build_cli_parser()
    rc_unk, _, _ = call_script_main_captured(_qbm_mod, ["unknown_cmd"])
    rc_confl = _qbm_cli._parse_qbm_cli_action(p.parse_args(["--check-only", "--update", "{}"]))[1]
    rc_auth = _qbm_cli._check_cli_ratchet_auth(p.parse_args(["check", "--allow-ratchet-down", "--metrics", mj]), "check")
    rc_nan = _qbm_cli._resolve_metrics_for_cli(p.parse_args(["check", "--file", str(bp), "--metrics", '{"x": NaN}']), "check", str(bp))[2]
    fake_runner.fail_mode = True
    rc_lfail, _, _ = call_script_main_captured(_qbm_mod, ["recalibrate", "--file", str(bp), "--live", "--with-coverage"])
    capsys.readouterr()

    bp2 = tmp_path / "ratchet_ws" / "nk_tracking" / "quality_baseline.json"
    bp2.parent.mkdir(parents=True)
    bp2.write_text(json.dumps({"unit_tests_passed": 99, "pass_rate_pct": 100.0, "per_grid_counts": {"G1": 1}, "hallucination_rate": 99.0}), encoding="utf-8")
    upd_flat = _qbm_mod.update_baseline_metrics(str(bp2), {**make_qbm_12_metrics(101, 91.0, 91.0, 81.0), "per_grid_counts": {"G1": 1}, "hallucination_rate": 99.0})
    saved_flat = json.loads(bp2.read_text(encoding="utf-8"))
    cas_rej = _qbm_mod.update_baseline_metrics(str(bp2), make_qbm_12_metrics(102, 92.0, 92.0, 82.0), expected_baseline_sha256="0" * 64)
    gov_auth.ensure_governance_hmac_key(repo_root=tmp_path)
    rec_tok_rej = _qbm_mod.recalibrate_baseline(str(bp2), target_golden_tests=95, allow_ratchet_down=True, governance_token="bad_tok", require_governance_auth=True)["status"]
    nan_exc = _call_exc_name(_qbm_const._atomic_write_baseline, str(tmp_path / "nan.json"), {"v": float("nan")})

    rc_rec_t = call_script_main_captured(_qbm_mod, ["recalibrate", "--file", str(tmp_path / "bp_rec.json"), "--target-tests", "130", "--json"])[0]
    rc_cov_miss = call_script_main_captured(_qbm_mod, ["check", "--check-only", "--file", str(bp), "--with-coverage", "--cov-json", str(tmp_path / "no_cov.json")])[0]
    rc_dur_bad = call_script_main_captured(_qbm_mod, ["check", "--file", str(bp), "--duration-ceiling-s", "-1", "--metrics", mj])[0]
    errs_one = all(r == 1 for r in (rc_unk, rc_confl, rc_auth, rc_nan, rc_lfail, rc_cov_miss, rc_dur_bad))
    assert (rc1, json.loads(out1_s)["verdict"], rc2, json.loads(out2_s)["status"], rc3, json.loads(out3_s)["status"]) == (0, "PASS", 0, "UPDATED", 0, "UPDATED")
    assert (len(fake_runner.calls), errs_one, rc_rec_t) == (2, True, 0)
    assert (upd_flat["status"], "per_grid_counts" in saved_flat["metrics"], cas_rej["status"], rec_tok_rej, nan_exc) == ("UPDATED", False, "REJECTED", "REJECTED", "ValueError")


@pytest.mark.integration
def test_c069_qbm_oracle_lock_coherence_integration(tmp_path: Path) -> None:
    """[C-069] Copre verifica coerenza oracle_lock.json e oracle_lock_holdout.json."""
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

    assert ("mancante" in c_miss, c_inv, c_emp) == (True, "INVALID_ROOT", "EMPTY")
    assert any("oracle_lock_holdout.json" in str(a.get("field")) for a in anoms_hub)
    assert ("Mismatch SHA-256" in c_mism, c_comb.startswith("Mismatch combined"), c_err.startswith("ERROR:")) == (True, True, True)
